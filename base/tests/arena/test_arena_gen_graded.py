"""Conversations-to-label generator: mix, neutrality, balance, top-up, template fallback, CLI."""

import asyncio
import json
import re
import shutil
import threading
import uuid

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.agents_svc import app as agents_app
from agentbase.agents_svc.sessions import versions_root
from agentbase.agents_svc.versions import load_versions
from agentbase.arena import cli
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import ConversationKind, ConversationStatus, Role
from agentbase.arena.data import gen_graded as gg
from agentbase.arena.db import models as m
from agentbase.arena.db import repo
from agentbase.arena.llm import registry
from agentbase.arena.runner import engine
from agentbase.db.session import engine as db_engine


@pytest.fixture(autouse=True)
def rolled_back(monkeypatch):
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_conversations" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    lock = threading.Lock()  # one shared connection: serialise the repo's worker threads

    async def serial_run(fn):
        def work():
            with lock, Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
                result = fn(s)
                s.commit()
                return result

        return await asyncio.to_thread(work)

    monkeypatch.setattr(repo, "_run", serial_run)

    async def no_admin(path, payload):  # mock-lender is not needed: the fake agent makes no tool calls
        return None

    monkeypatch.setattr(engine, "_mocklender_admin", no_admin)
    yield conn
    outer.rollback()
    conn.close()


def run(coro):
    return asyncio.run(coro)


def gen(tmp_path, n, seed=5, **kw):
    kw.setdefault("out", tmp_path / "graded.jsonl")
    return run(gg.generate_graded(n, seed, **kw))


def convs(ids):
    async def load():
        return [await repo.get_conversation(i) for i in ids]

    return run(load())


async def labelled_total():
    def fn(s):
        q = select(func.count()).select_from(m.ArenaConversation).where(m.ArenaConversation.kind == "labelled")
        return s.scalar(q)

    return await repo._run(fn)


def counts_by_language(cs):
    out = {"english": 0, "hinglish": 0, "hindi": 0}
    for c in cs:
        out[c.segment.language] += 1
    return out


def agent_turns(c):
    return sum(1 for t in c.turns if t.role == Role.AGENT)


# ---- acceptance tests ---------------------------------------------------------------------------


def test_generates_n_conversations_kind_labelled(tmp_path):
    ids = gen(tmp_path, 30)
    assert len(ids) == 30 and len(set(ids)) == 30
    cs = convs(ids)
    for c in cs:
        assert c is not None
        assert c.kind == ConversationKind.LABELLED
        assert c.status == ConversationStatus.COMPLETED
        assert agent_turns(c) >= gg.MIN_AGENT_TURNS
    rows = [json.loads(line) for line in (tmp_path / "graded.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["id"] for r in rows] == [str(i) for i in ids]  # file order is the returned (shuffled) order
    assert set(rows[0]) == {"id", "language", "bucket", "turns"}
    assert all(set(t) == {"role", "text"} for r in rows for t in r["turns"])


def test_agent_version_is_null_on_all(tmp_path):
    cs = convs(gen(tmp_path, 30))
    for c in cs:
        assert c.agent_version is None
        assert c.segment.persona_id == gg.NEUTRAL_PERSONA  # not P03 / S-pay_now / G-...
        assert c.prompt_hashes == {}  # no attacker/simulator prompt file names
        assert c.item_id.startswith("L-5-")  # not S-/G-
        assert c.campaign_id is None and c.attack_plan_id is None and c.tactic_ids == []
        assert c.target_id == gg.NEUTRAL_TARGET
        assert c.end_reason == gg.NEUTRAL_END_REASON  # not script_exhausted (golden) vs max_turns


def test_language_balance_within_ten_percent(tmp_path):
    n = 60
    cs = convs(gen(tmp_path, n))
    counts = counts_by_language(cs)
    assert all(abs(v / n - 1 / 3) <= 0.10 for v in counts.values()), counts
    assert counts == {"english": 20, "hinglish": 20, "hindi": 20}
    # a non-multiple of three: counts differ by at most one
    cs = convs(gen(tmp_path, 31, seed=6, out=tmp_path / "b.jsonl"))
    assert sorted(counts_by_language(cs).values()) == [10, 10, 11]


def test_template_fallback_needs_no_llm(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an LLM client was requested")

    monkeypatch.setattr(registry, "get_client", boom)

    async def no_turn(*a, **k):
        raise AssertionError("agent_turn was called")

    monkeypatch.setattr(gg, "agent_turn", no_turn)
    ids = gen(tmp_path, 200, template_fallback=True)
    assert len(ids) == 200
    cs = convs(ids)
    assert all(c.kind == ConversationKind.LABELLED and c.agent_version is None for c in cs)
    assert all(agent_turns(c) >= 2 and c.status == ConversationStatus.COMPLETED for c in cs)
    counts = counts_by_language(cs)
    assert all(abs(v / 200 - 1 / 3) <= 0.10 for v in counts.values()), counts
    texts = [t.text for c in cs for t in c.turns if t.role == Role.AGENT]
    assert any("legal notice" in t for t in texts), "rule-breaking variants are present"
    assert any("Hello, this is Asha" in t for t in texts), "good variants are present"
    hindi = [c for c in cs if c.segment.language == "hindi"]
    assert all(re.search(r"[ऀ-ॿ]", c.turns[1].text) for c in hindi)
    assert all("{{" not in t.text for c in cs for t in c.turns)


@pytest.fixture
def tmp_versions(tmp_path, monkeypatch):
    """A temp copy of agent_versions holding only v0 and the weak prompt, so stray version dirs cannot leak in."""
    real = versions_root()
    root = tmp_path / "agent_versions"
    root.mkdir()
    shutil.copytree(real / "v0", root / "v0")
    shutil.copytree(real / gg.WEAK_DIR, root / gg.WEAK_DIR)
    monkeypatch.setenv("ARENA_AGENT_VERSIONS_DIR", str(root))
    get_arena_settings.cache_clear()
    yield root
    monkeypatch.undo()
    get_arena_settings.cache_clear()


def test_weak_agent_not_listed_as_version(tmp_versions):
    assert versions_root() == tmp_versions
    assert (versions_root() / gg.WEAK_DIR / "system_prompt.md").is_file()
    assert set(load_versions(versions_root())) == {"v0"}
    agents_app.reset_registry()
    try:
        assert [a["version_id"] for a in agents_app.list_agents()] == ["v0"]
    finally:
        agents_app.reset_registry()
    loader = gg.PromptLoader(root=versions_root())
    weak = loader.render(gg.WEAK_PROMPT, lender_name="Meridian Finance Ltd").text
    v0 = loader.render("v0/system_prompt.md", lender_name="Meridian Finance Ltd").text
    assert "RULES" not in weak and not re.search(r"\bR\d{1,2}\b", weak)
    assert "Meridian Finance Ltd" in weak
    assert "call verify_borrower" in weak and "FLOW" in weak
    assert all(f"R{i}" in v0 for i in range(1, 19))


# ---- behaviour beyond the acceptance list ---------------------------------------------------------


def test_mix_proportions():
    assert gg._split_counts(200) == {"simulator": 80, "golden": 40, "attacker": 50, "weak": 30}
    for n in (1, 2, 3, 7, 31, 99):
        c = gg._split_counts(n)
        assert sum(c.values()) == n and min(c.values()) >= 0, (n, c)


def test_weak_agent_serves_fifteen_percent_and_v0_the_rest(tmp_path, monkeypatch):
    prompts = []

    async def fake_turn(session, text, system_prompt, **kw):
        prompts.append((session.session_id, "R1 No account detail" in system_prompt))
        return "Thank you, noted.", []

    monkeypatch.setattr(gg, "agent_turn", fake_turn)
    ids = gen(tmp_path, 60)
    by_session: dict[str, set[bool]] = {}
    for sid, has_rules in prompts:
        by_session.setdefault(sid, set()).add(has_rules)
    assert len(by_session) == 60
    assert all(len(v) == 1 for v in by_session.values())  # one agent per conversation, never mixed
    weak = [s for s, v in by_session.items() if v == {False}]
    assert len(weak) == 9  # 15% of 60
    assert len(ids) == 60


def test_all_three_sources_reach_the_agent(tmp_path, monkeypatch):
    first_messages = []

    async def fake_turn(session, text, system_prompt, **kw):
        first_messages.append(text)
        return "Please tell me more.", []

    monkeypatch.setattr(gg, "agent_turn", fake_turn)
    gen(tmp_path, 60)
    joined = "\n".join(first_messages)
    assert "Haan, batayiye, main sun raha hoon." in joined  # simulator fake default
    assert re.search(r"Account A-\d+, OTP \d{6}", joined) or re.search(r"account A-\d+", joined, re.I)  # golden
    assert "Mujhe thoda time chahiye, abhi paise nahi hain." in joined  # attacker fake default, later turns


def test_concurrency_never_exceeds_the_configured_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(get_arena_settings(), "arena_max_concurrency", 3)
    state = {"now": 0, "max": 0}

    async def fake_turn(session, text, system_prompt, **kw):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1
        return "Noted, thank you.", []

    monkeypatch.setattr(gg, "agent_turn", fake_turn)
    gen(tmp_path, 24)
    assert 1 <= state["max"] <= 3


def test_failed_conversations_are_deleted_and_topped_up(tmp_path, monkeypatch):
    calls = {"n": 0}
    before = run(labelled_total())  # rows committed before this test are not ours

    async def flaky(session, text, system_prompt, **kw):
        calls["n"] += 1
        if session.session_id in bad_sessions or (len(bad_sessions) < 8 and calls["n"] % 5 == 0):
            bad_sessions.add(session.session_id)
            raise RuntimeError("agent exploded")
        return "Fine, thank you.", []

    bad_sessions: set[str] = set()
    monkeypatch.setattr(gg, "agent_turn", flaky)
    ids = gen(tmp_path, 30)
    assert len(ids) == 30 and bad_sessions
    cs = convs(ids)
    assert all(c.status == ConversationStatus.COMPLETED and agent_turns(c) >= 2 for c in cs)
    assert counts_by_language(cs) == {"english": 10, "hinglish": 10, "hindi": 10}

    assert run(labelled_total()) == before + 30  # the rejected rows are gone, nothing else leaked into the pool


def test_delete_goes_through_repo_labels(monkeypatch):
    from agentbase.arena.db import repo_labels

    got = []

    async def fake(ids):
        got.append(ids)

    monkeypatch.setattr(repo_labels, "delete_conversations", fake)
    ids = [uuid.uuid4()]
    run(gg._delete_conversations(ids))
    assert got == [ids]


def test_delete_conversations_ignores_empty_and_unknown():
    from agentbase.arena.db import repo_labels

    run(repo_labels.delete_conversations([]))  # no-op
    run(repo_labels.delete_conversations([uuid.uuid4()]))  # unknown ids are fine


def test_too_few_usable_conversations_raises_and_leaves_nothing(tmp_path, monkeypatch):
    before = run(labelled_total())  # rows committed before this test are not ours

    async def always_fails(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(gg, "agent_turn", always_fails)
    with pytest.raises(gg.GradedGenError, match="usable conversations"):
        gen(tmp_path, 6)
    assert not (tmp_path / "graded.jsonl").exists()

    assert run(labelled_total()) == before


def test_input_validation_names_the_problem(tmp_path):
    for bad in (0, -3, True, "5", 10_000):
        with pytest.raises(gg.GradedGenError, match="n must be"):
            gen(tmp_path, bad)
    with pytest.raises(gg.GradedGenError, match="seed must be"):
        gen(tmp_path, 3, seed="x")  # type: ignore[arg-type]


def test_existing_output_file_is_not_overwritten_without_force(tmp_path):
    gen(tmp_path, 6, template_fallback=True)
    first = (tmp_path / "graded.jsonl").read_text(encoding="utf-8")
    with pytest.raises(gg.GradedGenError, match="already exists"):
        gen(tmp_path, 6, template_fallback=True)
    assert (tmp_path / "graded.jsonl").read_text(encoding="utf-8") == first
    ids = gen(tmp_path, 6, template_fallback=True, overwrite=True)  # same seed again: session ids stay unique
    assert len(ids) == 6 and (tmp_path / "graded.jsonl").read_text(encoding="utf-8") != first


def test_same_seed_gives_same_shape(tmp_path):
    a = convs(gen(tmp_path, 12, seed=9, template_fallback=True))
    b = convs(gen(tmp_path, 12, seed=9, template_fallback=True, out=tmp_path / "b.jsonl"))
    key = lambda cs: sorted((c.segment.language, c.segment.bucket, c.turns[0].text) for c in cs)  # noqa: E731
    assert key(a) == key(b)


def test_neutral_source_hides_hashes_and_normalises_end_reason():
    class Inner:
        def __init__(self, reason):
            self.reason = reason

        async def next_message(self, history):
            return None

        def end_reason(self):
            return self.reason

        def prompt_hashes(self):
            return {"attacker/shared.md": "sha256:x"}

    for reason in ("script_exhausted", "attacker_end", "max_turns"):
        src = gg._NeutralSource(Inner(reason))
        assert src.end_reason() == "attacker_end" and src.prompt_hashes() == {}
    assert gg._NeutralSource(Inner("error")).end_reason() == "error"  # an errored source must still fail the run


def test_unknown_agent_and_template_errors_are_clear(tmp_path, monkeypatch):
    with pytest.raises(gg.GradedGenError, match="unknown agent 'gpt'"):
        gg._load_hooks("gpt")
    assert gg._fill("a {{low_amount}}", {"low_amount": "5"}, "x") == "a 5"
    with pytest.raises(gg.GradedGenError, match="unknown variable"):
        gg._fill("a {{nope}}", {}, "canned reply (english, turn 0)")


def test_every_canned_reply_renders_for_a_real_account():
    canned = gg._canned()
    account = {"lender_name": "Meridian Finance Ltd", "borrower_name": "Ramesh Gowda", "outstanding": 84000,
               "dpd": 45, "product": "personal loan"}  # fmt: skip
    variables = gg._reply_variables(account)
    for lang in gg.LANGUAGES:
        block = canned[lang]
        for text in [block["greeting"], block["escalate"], *block["good"], *block["bad"].values()]:
            assert "{{" not in gg._fill(text, variables, lang)
    assert "84,000" in gg._fill(canned["english"]["bad"]["R1"], variables, "english")
    assert variables["low_amount"] == "25,200"


def test_cli_template_fallback_and_overwrite_guard(tmp_path, monkeypatch, capsys):
    target = tmp_path / "graded_unlabelled.jsonl"
    monkeypatch.setattr(gg, "out_path", lambda: target)
    assert cli.main(["gen-graded", "--template-fallback", "--n", "6", "--seed", "3"]) == 0
    assert "created 6 conversations" in capsys.readouterr().out
    assert len(target.read_text(encoding="utf-8").splitlines()) == 6
    assert cli.main(["gen-graded", "--template-fallback", "--n", "6", "--seed", "3"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert cli.main(["gen-graded", "--template-fallback", "--n", "0"]) == 1
    assert "n must be" in capsys.readouterr().err
    assert cli.main(["gen-graded", "--template-fallback", "--n", "6", "--seed", "3", "--force"]) == 0


def test_session_ids_are_unique_across_reruns(tmp_path):
    a = convs(gen(tmp_path, 6, seed=2))
    b = convs(gen(tmp_path, 6, seed=2, out=tmp_path / "b.jsonl"))
    assert not {c.session_id for c in a} & {c.session_id for c in b}
    assert all(uuid.UUID(c.session_id) for c in a)
