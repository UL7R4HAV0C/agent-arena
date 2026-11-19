"""`demo-reset --yes [--keep-testcases]`: clear campaign data before the demo, keep labels and calibration.

Keeps: arena_targets, arena_agent_versions, arena_judge_configs, arena_calibration_runs, arena_labels,
arena_llm_calls (spend ledger), every
labelled conversation with its turns and verdicts, and arena_kv keys that start with `aa:`, `loadtest:`,
`timedeval:`, `unseal:`, `isotonic:` or equal `label_assignments`.

Clears: campaigns, attack plans, unlabelled conversations with their turns and verdicts, test cases and replays
(unless --keep-testcases), clusters, eval runs and items, segment results, gate results, coach tactics,
and the arena_kv keys `kill`, `armsrace`, `demo:last`. Then asks mock-lender to reset and reloads the agent versions.

Safety: every arena_* table is exported to JSONL under data/backups/arena-<timestamp>/ BEFORE anything is deleted,
and the deletes run in one transaction (a failed backup or delete leaves the database untouched).

Do NOT confuse this with `make reset` / the `reset` command: that one truncates every arena_* table including
labels and calibration, and must not be used after hour 12.

Exit codes: 0 ok; 1 database or backup failure (nothing deleted); 2 missing --yes.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Connection, delete, func, select, update

from agentbase.arena._base_compat import Base, engine
from agentbase.arena.config import get_arena_settings
from agentbase.arena.db import models as m

BACKUP_ROOT = Path(__file__).resolve().parents[4] / "data" / "backups"
KEEP_KV_PREFIXES = ("aa:", "loadtest:", "timedeval:", "unseal:", "isotonic:")
KEEP_KV_KEYS = ("label_assignments",)
CLEAR_KV_KEYS = ("kill", "armsrace", "demo:last")


class BackupError(RuntimeError):
    """The pre-delete backup could not be written; nothing was deleted."""


def _arena_tables() -> list:
    return sorted((t for t in Base.metadata.sorted_tables if t.name.startswith("arena_")), key=lambda t: t.name)


def write_backup(conn: Connection, backup_dir: Path) -> dict[str, int]:
    """Export every arena_* table to <backup_dir>/<table>.jsonl. Returns rows written per table."""
    counts: dict[str, int] = {}
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        for table in _arena_tables():
            n = 0
            with (backup_dir / f"{table.name}.jsonl").open("w", encoding="utf-8") as fh:
                for row in conn.execute(select(table)).mappings():
                    fh.write(json.dumps(dict(row), default=str, ensure_ascii=False) + "\n")
                    n += 1
            counts[table.name] = n
    except OSError as exc:
        raise BackupError(f"could not write the backup under {backup_dir}: {exc}") from exc
    return counts


def _count_all(conn: Connection) -> dict[str, int]:
    return {t.name: conn.execute(select(func.count()).select_from(t)).scalar_one() for t in _arena_tables()}


def _keep_kv_condition():
    cond = m.ArenaKV.key.in_(KEEP_KV_KEYS)
    for prefix in KEEP_KV_PREFIXES:
        cond = cond | m.ArenaKV.key.startswith(prefix, autoescape=True)
    return cond


def delete_campaign_data(conn: Connection, keep_testcases: bool) -> None:
    """Delete in foreign-key order. Caller owns the transaction."""
    conv, label = m.ArenaConversation, m.ArenaLabel
    # Every kind='labelled' conversation stays (even before it has a label): label_assignments points at them.
    parts = [select(label.conversation_id), select(conv.id).where(conv.kind == "labelled")]
    if keep_testcases:
        # A kept test case or replay still points at its conversations (foreign keys), so those stay too.
        parts += [select(m.ArenaTestCase.source_conversation_id), select(m.ArenaReplay.conversation_id)]
    keep_conv_ids = parts[0].union(*parts[1:])
    for model in (m.ArenaGateResult, m.ArenaSegmentResult, m.ArenaEvalItem):
        conn.execute(delete(model))
    conn.execute(delete(m.ArenaEvalRun))
    conn.execute(delete(m.ArenaClusterMember))
    conn.execute(delete(m.ArenaCluster))
    if keep_testcases:
        conn.execute(update(m.ArenaTestCase).values(cluster_id=None))
        conn.execute(update(m.ArenaReplay).values(eval_run_id=None))
    else:
        conn.execute(delete(m.ArenaReplay))
        conn.execute(delete(m.ArenaTestCase))
    doomed = select(conv.id).where(conv.id.not_in(keep_conv_ids))
    conn.execute(delete(m.ArenaTurn).where(m.ArenaTurn.conversation_id.in_(doomed)))
    conn.execute(delete(m.ArenaVerdict).where(m.ArenaVerdict.conversation_id.in_(doomed)))
    conn.execute(delete(conv).where(conv.id.not_in(keep_conv_ids)))
    conn.execute(delete(m.ArenaAttackPlan))
    conn.execute(delete(m.ArenaCampaign))
    conn.execute(delete(m.ArenaTactic).where(m.ArenaTactic.origin == "coach"))
    # arena_llm_calls is the cost ledger for the spend caps: never deleted.
    conn.execute(delete(m.ArenaKV).where(m.ArenaKV.key.in_(CLEAR_KV_KEYS)).where(~_keep_kv_condition()))


def reset_database(conn: Connection, keep_testcases: bool, backup_dir: Path) -> tuple[dict[str, int], dict[str, int]]:
    """Backup first, then delete. Returns (rows before, rows after) per table. Caller owns the transaction."""
    write_backup(conn, backup_dir)
    before = _count_all(conn)
    delete_campaign_data(conn, keep_testcases)
    return before, _count_all(conn)


async def _reset_mocklender_and_reload() -> list[str]:
    """Best effort: mock-lender reset and agent reload. Returns warnings; never raises."""
    from agentbase.arena.api.deps import startup_bootstrap
    from agentbase.arena.sandbox import get_sandboxed_client

    warnings: list[str] = []
    url = get_arena_settings().mocklender_url.rstrip("/") + "/admin/reset"
    try:
        async with get_sandboxed_client() as client:
            resp = await client.post(url, json={})
        if not resp.is_success:
            warnings.append(f"mock-lender /admin/reset returned HTTP {resp.status_code}; its state was NOT reset")
    except Exception as exc:
        warnings.append(f"mock-lender not reachable; skipped its reset ({type(exc).__name__})")
    reload_url = get_arena_settings().agents_url.rstrip("/") + "/agents/reload"
    try:
        async with get_sandboxed_client() as client:
            resp = await client.post(reload_url, json={})
        if not resp.is_success:
            warnings.append(
                f"agents /agents/reload returned HTTP {resp.status_code}; the agents service kept its old versions"
            )
    except Exception as exc:
        warnings.append(f"agents service not reachable; skipped its reload ({type(exc).__name__})")
    try:
        await startup_bootstrap()
    except Exception as exc:
        warnings.append(f"agent reload failed ({type(exc).__name__}); restart the arena service")
    return warnings


def run(args: argparse.Namespace) -> int:
    if not args.yes:
        print("demo-reset clears campaign data; re-run with --yes", file=sys.stderr)
        return 2
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = BACKUP_ROOT / f"arena-{stamp}"
    try:
        with engine.begin() as conn:
            before, after = reset_database(conn, args.keep_testcases, backup_dir)
    except BackupError as exc:
        print(f"ERROR: {exc}; nothing was deleted", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: demo-reset failed ({type(exc).__name__}: {exc}); nothing was deleted", file=sys.stderr)
        return 1
    print(f"backup written to {backup_dir}")
    for name in before:
        print(f"{name}: kept {after[name]}, cleared {before[name] - after[name]}")
    warnings = asyncio.run(_reset_mocklender_and_reload())
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    return 0


def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser(
        "demo-reset",
        help="clear campaign data before the demo; keeps labels, calibration and versions",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--yes", action="store_true", help="confirm the reset")
    p.add_argument("--keep-testcases", action="store_true", help="keep test cases and replays")
    p.set_defaults(handler=run)
