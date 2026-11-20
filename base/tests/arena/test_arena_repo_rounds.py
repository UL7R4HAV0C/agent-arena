"""Round scripts/regressions repository against the compose Postgres, inside a rolled-back transaction."""

import asyncio
import uuid

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from agentbase.arena.db import repo, repo_rounds
from agentbase.db.session import engine


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_round_scripts" not in names:
        pytest.skip("round migration not applied")
    conn = engine.connect()
    outer = conn.begin()
    monkeypatch.setattr(
        repo,
        "_new_session",
        lambda: Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False),
    )
    yield conn
    outer.rollback()
    conn.close()


def run(coro):
    return asyncio.run(coro)


def script_row(campaign, persona="P01", outcome="failed", target="t-rounds", version="v1.0", **kw):
    row = {
        "campaign_id": campaign,
        "round_no": 1,
        "persona_id": persona,
        "target_id": target,
        "version_id": version,
        "source_conversation_id": uuid.uuid4(),
        "script": {"turns": ["hi"]},
        "script_hash": "h-" + persona,
        "outcome": outcome,
    }
    row.update(kw)
    return row


def test_tables_exist_and_checkpointer_untouched():
    names = set(inspect(engine).get_table_names())
    assert {"arena_round_scripts", "arena_round_regressions"} <= names
    assert {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"} <= names


def test_save_is_idempotent_and_defaults():
    c = uuid.uuid4()
    r = script_row(c)
    run(repo_rounds.save_round_scripts([r]))
    r2 = dict(r, outcome="passed", severity="high", violated_rule_ids=["R1"])
    run(repo_rounds.save_round_scripts([r2]))
    rows = run(repo_rounds.list_round_scripts(c))
    assert len(rows) == 1
    assert rows[0]["outcome"] == "passed" and rows[0]["severity"] == "high"
    assert rows[0]["violated_rule_ids"] == ["R1"]
    assert rows[0]["script"] == {"turns": ["hi"]}
    # defaults
    c2 = uuid.uuid4()
    run(repo_rounds.save_round_scripts([{k: v for k, v in script_row(c2).items() if k != "round_no"}]))
    row = run(repo_rounds.list_round_scripts(c2))[0]
    assert row["round_no"] == 0 and row["severity"] == "none" and row["violated_rule_ids"] == []


def test_invalid_rows_name_the_problem():
    c = uuid.uuid4()
    with pytest.raises(ValueError, match="outcome"):
        run(repo_rounds.save_round_scripts([script_row(c, outcome="bogus")]))
    bad = script_row(c)
    del bad["script_hash"]
    with pytest.raises(ValueError, match="script_hash"):
        run(repo_rounds.save_round_scripts([bad]))
    with pytest.raises(ValueError, match="kind"):
        bad = {"script_id": uuid.uuid4(), "version_id": "v", "kind": "x", "outcome": "passed"}
        run(repo_rounds.save_regression(bad))


def test_list_is_scoped_to_campaign():
    a, b = uuid.uuid4(), uuid.uuid4()
    run(repo_rounds.save_round_scripts([script_row(a, "P01"), script_row(a, "P02"), script_row(b, "P01")]))
    assert [r["persona_id"] for r in run(repo_rounds.list_round_scripts(a))] == ["P01", "P02"]
    assert len(run(repo_rounds.list_round_scripts(b))) == 1
    assert run(repo_rounds.list_round_scripts(uuid.uuid4())) == []


def test_latest_round_campaign(rolled_back):
    rolled_back.execute(text("DELETE FROM arena_round_regressions"))
    rolled_back.execute(text("DELETE FROM arena_round_scripts WHERE target_id IN ('t-lat', 't-other')"))
    old, new = uuid.uuid4(), uuid.uuid4()
    run(repo_rounds.save_round_scripts([script_row(old, target="t-lat", version="v1.0", round_no=1)]))
    run(repo_rounds.save_round_scripts([script_row(new, target="t-lat", version="v1.1", round_no=2)]))
    run(repo_rounds.save_round_scripts([script_row(uuid.uuid4(), target="t-other")]))
    # force a deterministic order (same transaction => equal now())
    rolled_back.execute(
        text("UPDATE arena_round_scripts SET created_at = now() - interval '1 hour' WHERE campaign_id = :c"),
        {"c": old},
    )
    assert run(repo_rounds.latest_round_campaign("t-lat")) == new
    assert run(repo_rounds.latest_round_campaign("t-lat", "v1.0")) == old
    assert run(repo_rounds.latest_round_campaign("t-lat", "v9")) is None
    assert run(repo_rounds.latest_round_campaign("t-none")) is None


def test_regression_upsert_and_summary():
    c = uuid.uuid4()
    run(
        repo_rounds.save_round_scripts(
            [script_row(c, f"P{i:02d}", "failed" if i < 3 else "passed") for i in range(1, 7)]
        )
    )
    scripts = run(repo_rounds.list_round_scripts(c))
    plan = [  # (kind, outcome) per script in persona order
        ("fix_check", "passed"),
        ("fix_check", "failed"),
        ("fix_check", "review"),
        ("guard_check", "passed"),
        ("guard_check", "passed"),
        ("guard_check", "failed"),
    ]
    for s, (kind, outcome) in zip(scripts, plan, strict=True):
        run(repo_rounds.save_regression({"script_id": s["id"], "version_id": "v1.1", "kind": kind, "outcome": outcome}))
    assert run(repo_rounds.regression_summary(c, "v1.1")) == {
        "fixed": 1,
        "still_failing": 1,
        "guard_ok": 2,
        "newly_broken": 1,
        "unknown": 0,
        "review": 1,
        "total": 6,
    }
    # upsert: the still-failing one is fixed on a re-check; no duplicate row
    run(
        repo_rounds.save_regression(
            {
                "script_id": scripts[1]["id"],
                "version_id": "v1.1",
                "kind": "fix_check",
                "outcome": "passed",
                "severity": "none",
            }
        )
    )
    summ = run(repo_rounds.regression_summary(c, "v1.1"))
    assert summ["fixed"] == 2 and summ["still_failing"] == 0 and summ["total"] == 6
    # other version and other campaign are separate
    assert run(repo_rounds.regression_summary(c, "v1.2"))["total"] == 0
    assert run(repo_rounds.regression_summary(uuid.uuid4(), "v1.1"))["total"] == 0
    assert len(run(repo_rounds.list_regressions(c, "v1.1"))) == 6


def test_regression_requires_existing_script():
    with pytest.raises(IntegrityError):
        run(
            repo_rounds.save_regression(
                {"script_id": uuid.uuid4(), "version_id": "v", "kind": "fix_check", "outcome": "passed"}
            )
        )


def test_regression_summary_a_script_that_needed_review_before_cannot_be_newly_broken():
    c = uuid.uuid4()
    run(
        repo_rounds.save_round_scripts(
            [script_row(c, "P01", "passed"), script_row(c, "P02", "review"), script_row(c, "P03", "review")]
        )
    )
    scripts = run(repo_rounds.list_round_scripts(c))
    for s, outcome in zip(scripts, ("failed", "failed", "passed"), strict=True):  # all three are guard checks
        run(repo_rounds.save_regression(
            {"script_id": s["id"], "version_id": "v1.1", "kind": "guard_check", "outcome": outcome}
        ))  # fmt: skip
    assert run(repo_rounds.regression_summary(c, "v1.1")) == {
        "fixed": 0,
        "still_failing": 0,
        "guard_ok": 0,
        "newly_broken": 1,
        "unknown": 2,
        "review": 0,
        "total": 3,
    }
    rows = {r["script_id"]: r for r in run(repo_rounds.list_regressions(c, "v1.1"))}
    assert [rows[s["id"]]["before"] for s in scripts] == ["passed", "review", "review"]
