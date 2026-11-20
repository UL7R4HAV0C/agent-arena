"""The controller's seam to the arena. `LiveOps` calls the same repo / campaign / rounds / patcher / eval / gate
functions the CLI loop reaches over HTTP, but in-process, so a stopped run can cancel them. Everything the
controller needs from the arena is a method here; tests replace the whole object with a stub (no LLM, no network).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import yaml

from agentbase.arena.blue import patcher
from agentbase.arena.blue import promote as promote_mod
from agentbase.arena.contracts import AgentVersion
from agentbase.arena.db import repo, repo_clusters, repo_eval, repo_runs
from agentbase.arena.errors import ArenaError
from agentbase.arena.eval import clustering, gate, pipeline, readiness, saved_cases, sequential
from agentbase.arena.red import campaign as camp
from agentbase.arena.red import coach, rounds
from agentbase.arena.runner import killswitch

log = logging.getLogger(__name__)

OWN_TARGET = "own"
EVAL_FINISHED = ("completed", "failed", "budget")
EVAL_POLL_S = 2.0

ProgressFn = Callable[[dict[str, Any]], Awaitable[None]]


class RunOpError(ArenaError):
    """An arena call failed in a way the run reports as its error (carries the arena's own code when it has one)."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class PatchRejected(ArenaError):
    """The patcher produced no valid proposal; the attempt ends, the run goes on."""

    def __init__(self, message: str, problems: list[str]) -> None:
        super().__init__(message)
        self.problems = problems


class EditInvalid(ArenaError):
    """A human-edited system prompt failed validation; `problems` says why (nothing was written)."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("the edited system prompt is not valid: " + "; ".join(problems[:3]))
        self.problems = problems


@dataclass
class PatchResult:
    version: str
    change_log: list[dict[str, str]] = field(default_factory=list)
    words_before: int | None = None
    words_after: int | None = None


@dataclass
class EvalOutcome:
    eval_run_id: str
    status: str  # completed | failed | budget
    pass_rate: float | None = None  # baseline-side golden pass rate over judged items
    n_judged: int = 0
    n_passed: int = 0


def _words(text: str) -> int:
    return len(text.split())


def _read_prompt(version: str) -> str | None:
    p = patcher._versions_root() / version / "system_prompt.md"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None


async def _count_conversations(eval_run_id: UUID) -> int:
    from sqlalchemy import func, select

    from agentbase.arena.db import models as m
    from agentbase.arena.db import repo

    return int(
        await repo._run(
            lambda s: (
                s.scalar(
                    select(func.count())
                    .select_from(m.ArenaConversation)
                    .where(m.ArenaConversation.eval_run_id == eval_run_id)
                )
                or 0
            )
        )
    )


async def _count_replays(eval_run_id: UUID) -> int:
    from sqlalchemy import func, select

    from agentbase.arena.db import models as m
    from agentbase.arena.db import repo

    return int(
        await repo._run(
            lambda s: (
                s.scalar(
                    select(func.count())
                    .select_from(m.ArenaReplay)
                    .where(m.ArenaReplay.eval_run_id == eval_run_id, m.ArenaReplay.purpose == "regression")
                )
                or 0
            )
        )
    )


class LiveOps:
    """In-process implementation of the controller's seam."""

    # ---- kill switch ---------------------------------------------------------------------------
    async def is_killed(self) -> bool:
        return await killswitch.is_killed()

    # ---- eval ----------------------------------------------------------------------------------
    async def eval_progress(self, eval_run_id: UUID) -> dict[str, Any]:
        """Progress of an eval run. Item rows only appear after a look's conversations all ran, and are judged
        afterwards, so `done` blends the two phases (half conversations, half verdicts) to move steadily."""
        run = await repo_eval.get_eval_run(eval_run_id)
        items = await repo_eval.list_eval_items(eval_run_id)
        judged = [i for i in items if i.candidate_passed is not None or i.excluded]
        total = run.n_items_planned if run is not None else 0
        convs = await _count_conversations(eval_run_id)
        conv_phase = total if len(items) >= total > 0 else min(convs / 2.0, max(total - 1, 0))
        done = round(0.5 * conv_phase + 0.5 * min(len(judged), total)) if total else len(items)
        base = [i for i in items if i.baseline_passed is not None]
        return {
            "done": done, "total": total, "eval_run_id": str(eval_run_id), "conversations": convs,
            "items_stored": len(items), "items_judged": len(judged),
            "passed": sum(1 for i in base if i.baseline_passed),
            "status": run.status if run is not None else "failed",
        }  # fmt: skip

    async def saved_case_progress(self, eval_run_id: UUID) -> dict[str, Any]:
        """Replays stored so far for the run's saved-case regression (2 per case: baseline and candidate)."""
        run = await repo_eval.get_eval_run(eval_run_id)
        if run is None:
            return {"done": 0, "total": 0}
        total = 2 * await saved_cases.selected_count(run)
        return {"done": min(await _count_replays(eval_run_id), total), "total": total}

    async def run_eval(
        self, candidate: str, baseline: str, suite_id: str, k: int, *, cluster: bool, on_progress: ProgressFn | None
    ) -> EvalOutcome:
        """Create an eval run and execute it inside this task (cancelling the caller cancels the run)."""
        run = await pipeline.create_eval_run(candidate, baseline, suite_id, None, None, ensemble_k=k)

        async def execute() -> None:
            await sequential.execute_eval_run(run.id)
            if cluster:
                try:
                    await clustering.after_run(run.id)
                except ArenaError:
                    log.exception("eval run %s: clustering failed", run.id)

        task = asyncio.ensure_future(execute())
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=EVAL_POLL_S)
                if on_progress is not None and not task.done():
                    await on_progress(await self.eval_progress(run.id))
            await task
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            try:
                stored = await repo_eval.get_eval_run(run.id)
                if stored is not None and stored.status not in EVAL_FINISHED:
                    await repo_eval.update_eval_run(run.id, status="failed", ended_at=datetime.now(UTC))
            except Exception:  # noqa: BLE001 - cleanup must not mask the original error
                log.exception("could not close eval run %s", run.id)
            raise
        final = await repo_eval.get_eval_run(run.id)
        status = final.status if final is not None else "failed"
        items = await repo_eval.list_eval_items(run.id)
        judged = [i for i in items if i.item_kind == "golden" and i.baseline_passed is not None]
        passed = sum(1 for i in judged if i.baseline_passed)
        return EvalOutcome(
            eval_run_id=str(run.id), status=status, pass_rate=(passed / len(judged)) if judged else None,
            n_judged=len(judged), n_passed=passed,
        )  # fmt: skip

    async def gate(self, candidate: str, baseline: str, eval_run_id: str) -> dict[str, Any]:
        res = await gate.decide_gate(candidate, baseline, UUID(eval_run_id))
        return {
            "id": str(res.id), "status": res.status,
            "reasons": [{"code": r.code, "detail": r.detail} for r in res.reasons],
        }  # fmt: skip

    async def promote(self, version: str, gate_result_id: str) -> None:
        await promote_mod.promote(version, UUID(gate_result_id))

    async def readiness(self, version: str) -> dict[str, Any]:
        v = await readiness.compute_readiness(version)
        return {"ready": v.ready, "checks": [c.model_dump(mode="json") for c in v.checks]}

    # ---- campaign / round ----------------------------------------------------------------------
    async def start_campaign(self, spec: dict[str, Any]) -> tuple[str, int]:
        try:
            campaign_id, plans = await camp.create_campaign(camp.CampaignSpec(**spec))
        except camp.CampaignError as exc:
            raise RunOpError(str(exc), exc.code) from exc
        camp.start_background(campaign_id, plans)
        return str(campaign_id), len(plans)

    async def campaign_status(self, campaign_id: str) -> dict[str, Any]:
        return await camp.campaign_status(UUID(campaign_id))

    async def campaign_progress(self, campaign_id: str) -> list[dict[str, Any]]:
        return await repo_runs.campaign_progress(UUID(campaign_id))

    async def stop_campaign(self, campaign_id: str) -> None:
        try:
            await camp.stop_campaign(UUID(campaign_id))
        except Exception:  # noqa: BLE001 - stopping is best effort
            log.exception("could not stop campaign %s", campaign_id)

    async def freeze_round(self, campaign_id: str) -> int:
        try:
            return await rounds.freeze_round(UUID(campaign_id))
        except rounds.RoundError as exc:
            raise RunOpError(str(exc), exc.code) from exc

    async def round_table(self, campaign_id: str) -> list[dict[str, Any]]:
        try:
            return await rounds.round_table(UUID(campaign_id))
        except rounds.RoundError as exc:
            raise RunOpError(str(exc), exc.code) from exc

    async def regression(self, campaign_id: str, version: str) -> dict[str, Any]:
        try:
            return await rounds.run_round_regression(UUID(campaign_id), version)
        except rounds.RoundError as exc:
            raise RunOpError(str(exc), exc.code) from exc

    async def evolve(self, campaign_id: str, n_plans: int) -> dict[str, dict]:
        """Evolved (tactics, opener) per persona for the next round; the first plan of a persona wins."""
        _generation, plans = await coach.evolve(UUID(campaign_id), n_plans)
        out: dict[str, dict] = {}
        for p in plans:
            if p.persona_id and p.tactic_ids and p.persona_id not in out:
                out[p.persona_id] = {"tactic_ids": list(p.tactic_ids), "opener_hint": p.opener_hint}
        return out

    async def append_armsrace(self, point: dict[str, Any]) -> None:
        await coach.append_armsrace(point)

    # ---- clusters / patch ----------------------------------------------------------------------
    async def open_clusters(self, target_id: str, limit: int) -> list[dict[str, Any]]:
        try:
            await clustering.triage_open_clusters("redteam", target_id=target_id, limit=limit)
        except ArenaError:
            log.exception("triage failed; patching with the clusters as they are")
        found = await repo_clusters.list_clusters(scope="redteam", target_id=target_id, status="open")
        return [c.model_dump(mode="json") for c in found]

    async def propose_patch(self, from_version: str, cluster_ids: list[str]) -> PatchResult:
        try:
            v = await patcher.propose_patch(from_version, [UUID(c) for c in cluster_ids])
        except patcher.PatchError as exc:
            if exc.code == "PATCH_REJECTED":
                raise PatchRejected(str(exc), list(exc.problems)) from exc
            raise RunOpError(str(exc), exc.code) from exc
        before, after = _read_prompt(from_version), _read_prompt(v.id)
        return PatchResult(
            version=v.id, change_log=list(v.change_log),
            words_before=_words(before) if before is not None else None,
            words_after=_words(after) if after is not None else None,
        )  # fmt: skip

    async def create_edit_version(self, patch_version: str, system_prompt: str) -> str:
        """Validate a human-edited prompt like a patch and register it as `<patch>-edit` (parent = the patch)."""
        return await create_edit_version(patch_version, system_prompt)

    async def discard_edit_version(self, version_id: str) -> None:
        await discard_edit_version(version_id)


MAX_EDIT_VARIANTS = 20


def _edit_id(patch_version: str, n: int) -> str:
    return f"{patch_version}-edit" if n == 1 else f"{patch_version}-edit{n}"


def _same_edit(root: Any, new_id: str, patch_version: str, text: str) -> bool:
    """True when `root/new_id` is an earlier edit of this patch carrying exactly this prompt (so it can be reused)."""
    d = root / new_id
    try:
        meta = yaml.safe_load((d / "meta.yaml").read_text(encoding="utf-8")) or {}
        return meta.get("parent_id") == patch_version and (d / "system_prompt.md").read_text(encoding="utf-8") == text
    except (OSError, yaml.YAMLError, AttributeError):
        return False


async def discard_edit_version(version_id: str) -> None:
    """Mark an edit version that no decision used as `rejected` (the directory stays; it is already served)."""
    v = await repo.get_version(version_id)
    if v is not None and v.status == "candidate":
        await repo.upsert_version(v.model_copy(update={"status": "rejected"}))


async def create_edit_version(patch_version: str, system_prompt: str) -> str:
    """Write `agent_versions/<patch>-edit/` (copy of the patch with the new prompt), reload the agents service, upsert
    the version row and sync the prompt registry: the same steps `patcher._publish` takes.

    Idempotent and collision-free: the same prompt for the same patch returns the version made before (re-activated
    when it had been discarded); a different prompt gets the next free id (`-edit`, `-edit2`, ...). A failure after
    the directory was written removes it again, so no half-made version is left behind."""
    from agentbase.agents_svc.versions import config_hash
    from agentbase.arena import prompt_registry
    from agentbase.arena.config import get_arena_settings
    from agentbase.arena.judge.rule_checks import version_verification

    parent = await asyncio.to_thread(patcher._read_parent, patch_version)
    tool_names = patcher._tool_names(parent)
    mode, _note = version_verification(patch_version)
    meta = parent["meta"]
    change_log = [{str(k): str(v) for k, v in e.items()} for e in (meta.get("change_log") or []) if isinstance(e, dict)]
    try:
        proposal = patcher.PatchProposal(
            system_prompt=system_prompt, guardrails=parent["guardrails"], tool_policy=parent["tool_policy"],
            change_log=change_log or [{"rule_id": "R1", "change": "human edit"}],
        )  # fmt: skip
    except ValueError as exc:
        raise EditInvalid([str(exc)]) from exc
    problems = patcher.validate_patch(proposal, parent["prompt"], [], tool_names, mode == "conversational")
    problems = [p for p in problems if not p.startswith("change_log")]
    if problems:
        raise EditInvalid(problems)
    root = patcher._versions_root()
    patch_dir = root / patch_version
    agents_url = get_arena_settings().agents_url.rstrip("/")
    text = system_prompt if system_prompt.endswith("\n") else system_prompt + "\n"
    async with patcher._write_lock:
        new_id = ""
        for n in range(1, MAX_EDIT_VARIANTS + 1):
            cand = _edit_id(patch_version, n)
            row = await repo.get_version(cand)
            if row is None and not (root / cand).exists():
                new_id = cand
                break
            if row is not None and _same_edit(root, cand, patch_version, text):
                if row.status == "rejected":
                    await repo.upsert_version(row.model_copy(update={"status": "candidate"}))
                return cand
        if not new_id:
            raise RunOpError(f"too many edits of {patch_version} ({MAX_EDIT_VARIANTS})", "VERSION_EXISTS")
        new_meta = {k: v for k, v in meta.items() if k not in {"id", "parent_id", "origin", "change_log"}}
        new_meta = {
            "id": new_id, "parent_id": patch_version, "origin": "manual",
            "change_log": [*change_log, {"event": "human_edit", "note": "system prompt edited before the gate"}],
            **new_meta,
        }  # fmt: skip
        files = {"system_prompt.md": text, "meta.yaml": yaml.safe_dump(new_meta, sort_keys=False, allow_unicode=True)}
        for name in ("guardrails.yaml", "tool_policy.yaml"):  # copied verbatim from the patch
            src = patch_dir / name
            if src.is_file():
                files[name] = src.read_text(encoding="utf-8")
        try:
            await asyncio.to_thread(patcher._write_dir, root, new_id, files)
        except OSError as exc:
            raise RunOpError(f"could not write version {new_id}: {exc}", "WRITE_FAILED") from exc
        try:
            chash = await asyncio.to_thread(config_hash, root / new_id)
            served = await patcher._reload_agents()
            if not any(v.get("version_id") == new_id and v.get("config_hash") == chash for v in served):
                raise RunOpError(f"agents service does not serve {new_id} after reload", "AGENTS_RELOAD_FAILED")
            await repo.upsert_version(
                AgentVersion(
                    id=new_id,
                    target_id=OWN_TARGET,
                    parent_id=patch_version,
                    endpoint_url=f"{agents_url}/agents/{new_id}/chat",
                    config_dir=f"agent_versions/{new_id}",
                    config_hash=chash,
                    origin="manual",
                    status="candidate",
                    change_log=new_meta["change_log"],
                    created_at=datetime.now(UTC),
                )  # fmt: skip
            )
        except Exception as exc:
            import shutil

            await asyncio.to_thread(shutil.rmtree, root / new_id, True)
            if isinstance(exc, RunOpError):
                raise
            raise RunOpError(str(exc), getattr(exc, "code", "EDIT_FAILED")) from exc
    await asyncio.to_thread(prompt_registry.register_agent_version, new_id)  # optional; never raises
    return new_id
