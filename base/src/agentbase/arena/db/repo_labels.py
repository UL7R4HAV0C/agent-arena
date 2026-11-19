"""Label storage: arena_labels rows and the labelled-conversation queries around them.

Built on `repo._run`, so tests that replace `repo._new_session` also redirect these functions.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agentbase.arena.contracts import ConversationKind
from agentbase.arena.db import models as m
from agentbase.arena.db import repo

UNASSIGNED_SPLIT = "unassigned"


def _label_dict(r: m.ArenaLabel) -> dict[str, Any]:
    return {
        "conversation_id": r.conversation_id,
        "labeller": r.labeller,
        "quality": r.quality,
        "passed": r.passed,
        "failure_tags": list(r.failure_tags or []),
        "split": r.split,
        "source": r.source,
    }


async def conversation_kinds(ids: list[UUID]) -> dict[UUID, str]:
    def fn(s: Session) -> dict[UUID, str]:
        rows = s.execute(
            select(m.ArenaConversation.id, m.ArenaConversation.kind).where(m.ArenaConversation.id.in_(ids))
        )
        return {r[0]: r[1] for r in rows}

    return await repo._run(fn)


async def unlabelled_pool() -> list[UUID]:
    """Labelled-kind conversations that carry no organizer label, oldest first (stable order)."""

    def fn(s: Session) -> list[UUID]:
        C, L = m.ArenaConversation, m.ArenaLabel
        organizer = select(L.conversation_id).where(L.source == "organizer")
        q = (
            select(C.id)
            .where(C.kind == ConversationKind.LABELLED.value, C.id.not_in(organizer))
            .order_by(C.created_at, C.id)
        )
        return list(s.scalars(q))

    return await repo._run(fn)


async def upsert_label(
    conversation_id: UUID,
    labeller: str,
    quality: int,
    passed: bool,
    failure_tags: list[str],
    source: str = "team",
    split: str | None = None,
) -> None:
    """Insert or replace one (conversation, labeller) row. A new row inherits the split of its siblings."""

    def fn(s: Session) -> None:
        L = m.ArenaLabel
        use_split = split
        if use_split is None:
            use_split = s.scalar(select(L.split).where(L.conversation_id == conversation_id).limit(1))
        values = {
            "conversation_id": conversation_id,
            "labeller": labeller,
            "quality": quality,
            "passed": passed,
            "failure_tags": list(failure_tags),
            "split": use_split or UNASSIGNED_SPLIT,
            "source": source,
        }
        stmt = pg_insert(L).values(**values)
        update_cols = {k: v for k, v in values.items() if k not in ("conversation_id", "labeller", "split")}
        if split is not None:
            update_cols["split"] = split
        s.execute(stmt.on_conflict_do_update(index_elements=["conversation_id", "labeller"], set_=update_cols))

    await repo._run(fn)


async def all_labels(conversation_ids: list[UUID] | None = None) -> list[dict[str, Any]]:
    def fn(s: Session) -> list[dict[str, Any]]:
        q = select(m.ArenaLabel).order_by(m.ArenaLabel.conversation_id, m.ArenaLabel.labeller)
        if conversation_ids is not None:
            q = q.where(m.ArenaLabel.conversation_id.in_(conversation_ids))
        return [_label_dict(r) for r in s.scalars(q)]

    return await repo._run(fn)


async def labelled_ids_for(labeller: str) -> set[UUID]:
    def fn(s: Session) -> set[UUID]:
        return set(s.scalars(select(m.ArenaLabel.conversation_id).where(m.ArenaLabel.labeller == labeller)))

    return await repo._run(fn)


async def set_splits(assignment: dict[UUID, str]) -> None:
    """Write the split onto every label row of each conversation."""

    def fn(s: Session) -> None:
        by_split: dict[str, list[UUID]] = {}
        for cid, sp in assignment.items():
            by_split.setdefault(sp, []).append(cid)
        for sp, ids in by_split.items():
            s.execute(update(m.ArenaLabel).where(m.ArenaLabel.conversation_id.in_(ids)).values(split=sp))

    await repo._run(fn)


async def conversation_meta(ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    """language, bucket, persona and plain turns (role, text only) for the given conversations."""

    def fn(s: Session) -> dict[UUID, dict[str, Any]]:
        C = m.ArenaConversation
        rows = {r.id: r for r in s.scalars(select(C).where(C.id.in_(ids)))}
        turns = repo._turns_for(s, list(rows))
        return {
            cid: {
                "language": r.language,
                "bucket": r.bucket,
                "persona": r.persona_id,
                "turns": [{"role": t.role, "text": t.text} for t in sorted(turns.get(cid, []), key=lambda t: t.idx)],
            }
            for cid, r in rows.items()
        }

    return await repo._run(fn)


async def delete_conversations(ids: list[UUID]) -> None:
    """Remove conversations (and their turns) by id; a no-op for an empty list."""
    if not ids:
        return

    def fn(s: Session) -> None:
        s.execute(delete(m.ArenaTurn).where(m.ArenaTurn.conversation_id.in_(ids)))
        s.execute(delete(m.ArenaConversation).where(m.ArenaConversation.id.in_(ids)))

    await repo._run(fn)
