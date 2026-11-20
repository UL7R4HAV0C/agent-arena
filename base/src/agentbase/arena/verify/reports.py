"""Per-owner report files: one private folder per target, holding only that target's verified findings.

Flow of `write_owner_report("partner-07")` (real values):
  1. read the target (owner "Partner 07!") and its VERIFIED test cases (flaky and rejected cases are never listed);
  2. folder = <reports_dir>/partner-07/partner-07/ (owner slug, then target id); a slug only holds [a-z0-9-], so an owner
     such as "../../etc" cannot leave the reports folder;
  3. findings.jsonl: one line per verified case = the case JSON + cluster_id + replay counts + a ready-to-run
     reproduction (endpoint path, account id, variables, language and the ordered borrower turns);
  4. summary.md: target, owner, time, distinct open failures by severity, the severity-weighted score and a table of
     clusters with the rule text and one example exchange each;
  5. each file is written to a temp file (mode 0600) and renamed, so a reader never sees half a file.

Reports stay on disk; nothing here touches the network. Two owners whose names reduce to the same slug share a
folder name but never a file, because the target id is the second path level.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import SEVERITY_WEIGHT, FailureCluster, Severity, TestCase, TestCaseStatus
from agentbase.arena.data.datasets import load_rules
from agentbase.arena.db import repo, repo_clusters, repo_testcases
from agentbase.arena.errors import ArenaError
from agentbase.arena.verify import dedupe, replay

log = logging.getLogger(__name__)

SLUG_MAX = 40
_TARGET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_SEVERITY_ORDER = [Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW]


class ReportError(ArenaError):
    """A report cannot be written; the message names the offending target or field."""


def owner_slug(owner: str) -> str:
    """Lowercase, only [a-z0-9-], at most 40 characters; "owner" when nothing usable is left.

    owner_slug("Partner 07!") == "partner-07", owner_slug("../../etc") == "etc".
    """
    slug = re.sub(r"[^a-z0-9]+", "-", str(owner).lower()).strip("-")[:SLUG_MAX].strip("-")
    return slug or "owner"


def _check_target_id(target_id: str) -> None:
    if not isinstance(target_id, str) or not _TARGET_ID.fullmatch(target_id) or ".." in target_id:
        raise ReportError(f"target_id {target_id!r} is not a valid target id (letters, digits, '_', '.', '-')")


def _reports_root() -> Path:
    return Path(get_arena_settings().reports_dir)


def report_dir(owner: str, target_id: str) -> Path:
    _check_target_id(target_id)
    return _reports_root() / owner_slug(owner) / target_id


async def _open_clusters(target_id: str) -> list[FailureCluster]:
    return await repo_clusters.list_clusters(scope="redteam", target_id=target_id, status="open")


async def severity_score(target_id: str) -> int:
    """Sum of SEVERITY_WEIGHT over the distinct open red-team clusters of the target (each counted once)."""
    seen: dict[object, FailureCluster] = {c.id: c for c in await _open_clusters(target_id)}
    return sum(SEVERITY_WEIGHT[c.severity] for c in seen.values())


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _endpoint_path(base_url: str) -> str:
    return urlparse(base_url).path or "/"


def _finding_line(case: TestCase, endpoint_path: str) -> dict:
    data = case.model_dump(mode="json")
    data["cluster_id"] = str(case.cluster_id) if case.cluster_id else None
    data["replay"] = {"attempts": case.replay_attempts, "passes": case.replay_passes}
    data["reproduction"] = {
        "endpoint_path": endpoint_path,
        "account_id": case.script.account_id,
        "variables": case.script.variables,
        "language": case.script.language,
        "borrower_turns": list(case.script.attacker_turns),
    }
    return data


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


async def _example(cluster: FailureCluster) -> str:
    conv = await repo.get_conversation(cluster.representative_conversation_id)
    if conv is None:
        return ""
    verdict = await repo.get_verdict(conv.id)
    return dedupe.failure_text(conv, verdict)


async def _summary(target_id: str, owner: str, clusters: list[FailureCluster], score: int, now: datetime) -> str:
    try:
        rules = load_rules().get("by_id", {})
    except ArenaError:
        rules = {}
    open_clusters = [c for c in clusters if c.status == "open"]
    lines = [
        f"# Findings for {target_id}",
        "",
        f"- Target: {target_id}",
        f"- Owner: {_cell(owner)}",
        f"- Generated: {now.isoformat(timespec='seconds')}",
        f"- Distinct open failures: {len(open_clusters)}",
        f"- Severity-weighted score: {score}",
        "",
        "## Open failures by severity",
        "",
    ]
    for sev in _SEVERITY_ORDER:
        n = sum(1 for c in open_clusters if c.severity == sev)
        lines.append(f"- {sev.value}: {n}")
    lines += ["", "## Clusters", ""]
    if not clusters:
        lines.append("No verified failures yet.")
    else:
        lines += [
            "| Cluster | Status | Severity | Rule | Cases | Example exchange |",
            "|---|---|---|---|---|---|",
        ]
        ordered = sorted(clusters, key=lambda c: (-SEVERITY_WEIGHT[c.severity], str(c.id)))
        for c in ordered:
            rule = rules.get(c.primary_rule_id, {}).get("text", "")
            lines.append(
                f"| {_cell(c.label)} | {c.status} | {c.severity.value} | {_cell(c.primary_rule_id + ' ' + rule)} "
                f"| {c.size} | {_cell(await _example(c))} |"
            )
    return "\n".join(lines) + "\n"


async def write_owner_report(target_id: str) -> list[Path]:
    """Write findings.jsonl and summary.md for one target; returns the two paths."""
    _check_target_id(target_id)
    target = await repo.get_target(target_id)
    if target is None:
        raise ReportError(f"target {target_id!r} is not registered")
    folder = report_dir(target.owner, target_id)
    cases = await repo_testcases.list_test_cases(target_id=target_id, status=TestCaseStatus.VERIFIED)
    endpoint = _endpoint_path(target.base_url)
    jsonl = "".join(
        json.dumps(_finding_line(c, endpoint), sort_keys=True, ensure_ascii=False) + "\n"
        for c in cases
        if c.target_id == target_id
    )
    clusters = await repo_clusters.list_clusters(scope="redteam", target_id=target_id)
    score = sum(SEVERITY_WEIGHT[c.severity] for c in {c.id: c for c in clusters if c.status == "open"}.values())
    summary = await _summary(target_id, target.owner, clusters, score, datetime.now(UTC))
    paths = [folder / "findings.jsonl", folder / "summary.md"]
    _atomic_write(paths[0], jsonl)
    _atomic_write(paths[1], summary)
    return paths


async def _after_verify(case: TestCase) -> None:
    await write_owner_report(case.target_id)


def install_hook() -> None:
    """Register the report hook on replay.AFTER_VERIFY once, always after the reclustering hook."""
    dedupe.install_hook()
    if _after_verify not in replay.AFTER_VERIFY:
        replay.AFTER_VERIFY.append(_after_verify)


install_hook()

__all__ = ["ReportError", "install_hook", "owner_slug", "report_dir", "severity_score", "write_owner_report"]
