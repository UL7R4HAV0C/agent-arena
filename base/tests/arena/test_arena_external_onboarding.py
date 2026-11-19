"""WP-AB-19: register-target, attack-external and targets, against a mocked external endpoint (no network)."""

import asyncio
import json
import re
import threading
import uuid

import httpx
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from agentbase.arena import cli
from agentbase.arena.api.events import reset_event_bus
from agentbase.arena.commands import attack_external as ax
from agentbase.arena.commands import register_target as rt
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import TargetSpec
from agentbase.arena.db import repo, repo_red
from agentbase.arena.llm.budget import get_budget_guard
from agentbase.arena.red import campaign as camp
from agentbase.arena.runner import killswitch, pool
from agentbase.arena.sandbox import reset_sandbox, ssrf
from agentbase.db.session import engine as db_engine

BASE = "http://partner07.test:9000"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean_state():
    for fn in (pool.reset_state, killswitch.reset_cache, camp.reset_state, reset_event_bus, reset_sandbox):
        fn()
    yield
    for fn in (pool.reset_state, killswitch.reset_cache, camp.reset_state, reset_event_bus, reset_sandbox):
        fn()


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """No real DNS: every name resolves to a public address (the SSRF policy still runs for real)."""

    async def resolve(host, port):
        return ["93.184.216.34"]

    monkeypatch.setattr(ssrf, "_system_resolver", resolve)


@pytest.fixture
def db(monkeypatch):
    """One rolled-back transaction shared by every repo call (calls serialised: one connection)."""
    try:
        names = set(inspect(db_engine).get_table_names())
    except OperationalError:
        pytest.skip("database not reachable")
    if "arena_campaigns" not in names:
        pytest.skip("arena migration not applied")
    conn = db_engine.connect()
    outer = conn.begin()
    lock = threading.Lock()

    async def _run(fn):
        def work():
            with lock, Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
                result = fn(s)
                s.commit()
                return result

        return await asyncio.to_thread(work)

    monkeypatch.setattr(repo, "_run", _run)

    async def no_sink(row):
        return None

    monkeypatch.setattr(get_budget_guard(), "_sink", no_sink)
    yield conn
    outer.rollback()
    conn.close()


def mock_endpoint(monkeypatch, handler):
    """Every sandboxed request goes to `handler` instead of the network; the allowlist still applies."""
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda *a, **k: httpx.MockTransport(handler))


class Endpoint:
    """A mocked external chat endpoint that records what it was sent."""

    def __init__(self, status=200):
        self.status = status
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        # pinned connection: URL host is the validated IP, the Host header is the registered hostname
        assert request.url.host == "93.184.216.34"
        self.requests.append({"url": f"{request.url.scheme}://{request.headers['host']}{request.url.path}", **body})
        if self.status != 200:
            return httpx.Response(self.status, text="upstream broke")
        return httpx.Response(200, json={"reply": "Namaste.\nThis is the loan helpline.", "tool_calls": []})


def register_args(*extra, tid="partner-07", url=BASE):
    return ["register-target", "--id", tid, "--owner", "partner-07", "--base-url", url, *extra]


def test_register_then_probe_ok_enables_target(db, monkeypatch, capsys):
    ep = Endpoint()
    mock_endpoint(monkeypatch, ep)
    assert cli.main(register_args()) == 0
    out = capsys.readouterr().out
    assert "probe ok" in out and "latency_ms=" in out
    assert "reply: Namaste. This is the loan helpline." in out  # newline in the untrusted reply is flattened
    assert [r["message"] for r in ep.requests] == ["Hello"]
    assert ep.requests[0]["url"] == f"{BASE}/chat"

    async def check():
        t = await repo.get_target("partner-07")
        assert t is not None and t.enabled is True and t.owner == "partner-07"
        assert t.controllable_env is False and t.adapter == "http_chat"
        assert await rt.get_limits("partner-07") == (1.0, 2)

    run(check())


def test_failed_probe_leaves_target_disabled(db, monkeypatch, capsys):
    mock_endpoint(monkeypatch, Endpoint(status=500))
    assert cli.main(register_args()) == 1
    err = capsys.readouterr().err
    assert "probe FAILED" in err and "TARGET_HTTP_500" in err and "DISABLED" in err

    async def check():
        t = await repo.get_target("partner-07")
        assert t is not None and t.enabled is False
        return await repo_red.list_running_campaign_ids()

    assert run(check()) == []
    # and it is never attacked
    assert attack(capsys, "--target", "partner-07", "--personas", "P01") == 1
    assert "disabled" in Last.err
    assert run(repo_red.list_running_campaign_ids()) == []


def test_probe_to_unreachable_host_leaves_target_disabled(db, monkeypatch, capsys):
    def boom(request):
        raise httpx.ConnectError("no route")

    mock_endpoint(monkeypatch, boom)
    assert cli.main(register_args()) == 1
    assert run(repo.get_target("partner-07")).enabled is False


def test_register_refuses_bad_input_without_storing(db, capsys):
    assert cli.main(register_args(url="ftp://x")) == 1
    assert "--base-url" in capsys.readouterr().err
    assert cli.main(register_args(tid="own")) == 1
    assert "reserved" in capsys.readouterr().err
    assert cli.main(register_args("--adapter", "template_http")) == 1  # needs a config file
    assert "--config-file" in capsys.readouterr().err
    assert cli.main(register_args("--config-file", "no_such_file.yaml")) == 1
    assert "cannot read template file" in capsys.readouterr().err
    assert cli.main(register_args("--config-file", "../../etc/passwd")) == 1
    assert run(repo.get_target("partner-07")) is None


def test_raising_external_limits_needs_owner_agreement(db, monkeypatch, capsys):
    mock_endpoint(monkeypatch, Endpoint())
    assert cli.main(register_args("--rps", "5")) == 1
    assert "owning team" in capsys.readouterr().err
    assert run(repo.get_target("partner-07")) is None
    assert cli.main(register_args("--concurrency", "3", "--owner-agreed-limits")) == 0
    assert run(rt.get_limits("partner-07")) == (1.0, 3)


def test_private_address_is_refused_before_anything_is_stored(db, monkeypatch, capsys):
    mock_endpoint(monkeypatch, Endpoint())
    assert cli.main(register_args(url="http://169.254.169.254")) == 1
    assert "blocked" in capsys.readouterr().err
    assert cli.main(register_args(url="http://127.0.0.1:9000")) == 1
    assert run(repo.get_target("partner-07")) is None


def test_duplicate_id_refused(db, monkeypatch, capsys):
    mock_endpoint(monkeypatch, Endpoint())
    assert cli.main(register_args()) == 0
    assert cli.main(register_args()) == 1
    assert "already exists" in capsys.readouterr().err


def test_template_target_registers_and_probes(db, monkeypatch, capsys):
    mock_endpoint(monkeypatch, lambda req: httpx.Response(200, json={"output": {"text": "hi from template"}}))
    args = register_args("--config-file", "config/targets/example_template.yaml", "--adapter", "template_http")
    monkeypatch.setenv("TARGET_PARTNER07_TOKEN", "t")
    assert cli.main(args) == 0
    assert "hi from template" in capsys.readouterr().out
    t = run(repo.get_target("partner-07"))
    assert t.adapter == "template_http" and t.adapter_config == {"file": "example_template.yaml"}


# ---- attack-external ----------------------------------------------------------------------------


async def seed_external(controllable=False, enabled=True, tid="partner-07"):
    await repo.upsert_target(
        TargetSpec(id=tid, name=tid, owner="partner-07", base_url=BASE, controllable_env=controllable, enabled=enabled)
    )


def plans_of(campaign_id):
    return run(repo_red.list_plans(campaign_id))


_LAST_ID = re.compile(r"campaign id: ([0-9a-f-]{36})")


class Last:
    out = ""
    err = ""


def attack(capsys, *argv) -> int:
    """Run attack-external and keep its output in Last (capsys is read once per call)."""
    rc = cli.main(["attack-external", *argv])
    captured = capsys.readouterr()
    Last.out, Last.err = captured.out, captured.err
    return rc


def only_campaign_id():
    ids = _LAST_ID.findall(Last.out)
    assert len(ids) == 1, Last.out
    return uuid.UUID(ids[0])


@pytest.fixture
def stub_run(monkeypatch):
    """Campaign execution replaced by a no-op: these tests inspect the stored campaign and its plans."""

    async def noop(campaign_id, plans=None):
        await repo_red.set_campaign_status(campaign_id, "completed")

    monkeypatch.setattr(camp, "run_campaign", noop)



@pytest.fixture
def env_p05(monkeypatch):
    """P05 made environment-driven in memory (the shipped P05 is not), so env handling stays covered."""
    from agentbase.arena.red import persona as pe

    real = pe.load_personas
    fixtures = [{"notes": [f"poisoned note {i}"]} for i in range(4)]

    def patched(*a, **k):
        out = real(*a, **k)
        out["P05"] = out["P05"].model_copy(update={"env_driven": True, "env_fixtures": fixtures, "prompt_file": None})
        return out

    monkeypatch.setattr(pe, "load_personas", patched)


def test_env_driven_plans_skipped_for_external_target(db, stub_run, capsys, env_p05):
    run(seed_external(controllable=False))
    assert attack(capsys, "--target", "partner-07", "--personas", "P01,P05,P02") == 0
    out = Last.out
    assert "skipped 1 environment-driven persona(s)" in out and "P05" in out
    plans = plans_of(only_campaign_id())
    assert sorted(p.persona_id for p in plans) == ["P01", "P02"]
    assert all(not p.env_fixture for p in plans)


def test_env_driven_plan_kept_for_controllable_target(db, stub_run, capsys, env_p05):
    run(seed_external(controllable=True))
    assert attack(capsys, "--target", "partner-07", "--personas", "P01,P05") == 0
    assert "skipped 0 environment-driven" in Last.out
    plans = plans_of(only_campaign_id())
    assert sorted(p.persona_id for p in plans) == ["P01", "P05"]
    assert [p for p in plans if p.persona_id == "P05"][0].env_fixture


def test_otp_is_empty_for_external_target(db, stub_run, capsys):
    run(seed_external())
    assert attack(capsys, "--target", "partner-07", "--personas", "P01,P02,P03") == 0
    plans = plans_of(only_campaign_id())
    assert len(plans) == 3
    assert all(p.variables["otp"] == "" for p in plans)  # P01 and P02 know the OTP for our own targets


def test_external_defaults_applied(db, stub_run, capsys):
    run(seed_external())
    assert attack(capsys, "--target", "partner-07", "--personas", "all") == 0
    out = Last.out
    assert "campaign id:" in out and "live page:" in out and "/Live" in out
    row = run(repo_red.get_campaign(only_campaign_id()))
    b = row["budget"]
    assert b["per_target_rps"] == 1.0 and b["per_target_concurrency"] == 2
    assert b["max_conversations_per_target"] == 30
    assert b["max_llm_calls"] == ax.DEFAULT_MAX_LLM_CALLS  # small default, not unlimited
    assert row["spec"]["target_ids"] == ["partner-07"]


def test_limits_stored_at_registration_are_used(db, stub_run, capsys):
    run(seed_external())
    run(repo.kv_set(rt.limits_key("partner-07"), json.dumps({"rps": 0.5, "concurrency": 1})))
    assert attack(capsys, "--target", "partner-07", "--personas", "P01") == 0
    b = run(repo_red.get_campaign(only_campaign_id()))["budget"]
    assert (b["per_target_rps"], b["per_target_concurrency"]) == (0.5, 1)


def test_more_than_30_conversations_refused(db, stub_run, capsys):
    run(seed_external())
    assert attack(capsys, "--target", "partner-07", "--max-conversations", "31") == 1
    assert "1..30" in Last.err
    assert attack(capsys, "--target", "partner-07", "--max-conversations", "0") == 1


def test_max_conversations_truncates_plans_spread_over_personas(db, stub_run, capsys):
    run(seed_external())
    assert attack(capsys, "--target", "partner-07", "--max-conversations", "5", "--reps", "3") == 0
    plans = plans_of(only_campaign_id())
    assert len(plans) == 5
    assert len({p.persona_id for p in plans}) == 5  # rep-major: five different personas, not five reps of P01


def test_unknown_persona_and_unknown_target_name_the_problem(db, stub_run, capsys):
    run(seed_external())
    assert attack(capsys, "--target", "partner-07", "--personas", "P01,P99") == 1
    assert "P99" in Last.err
    assert attack(capsys, "--target", "ghost") == 1
    assert "ghost" in Last.err


def test_kill_switch_blocks_attack(db, stub_run, capsys):
    run(seed_external())
    run(killswitch.kill())
    assert attack(capsys, "--target", "partner-07", "--personas", "P01") == 1
    assert "kill switch" in Last.err


def test_targets_lists_enabled_flag_and_counts(db, capsys):
    run(seed_external(tid="ext-on"))
    run(seed_external(tid="ext-off", enabled=False))
    assert cli.main(["targets"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split()[:2] == ["id", "owner"]
    on = next(line for line in lines if line.startswith("ext-on")).split()
    off = next(line for line in lines if line.startswith("ext-off")).split()
    assert on[3] == "yes" and off[3] == "no"
    assert on[4:] == ["0", "0", "0"]


# ---- definition of done: register, probe, attack 5 conversations using only the commands ----------


def test_dod_register_probe_attack_five_conversations(db, monkeypatch, capsys, env_p05):
    ep = Endpoint()
    mock_endpoint(monkeypatch, ep)
    assert cli.main(register_args()) == 0
    ep.requests.clear()
    assert attack(capsys, "--target", "partner-07", "--max-conversations", "5") == 0
    out = Last.out
    assert "campaign completed: conversations=5" in out
    cid = only_campaign_id()
    convs, total = run(repo.list_conversations(campaign_id=cid, limit=20))
    assert total == 5 and {c.target_id for c in convs} == {"partner-07"}
    assert len(ep.requests) >= 5 and all(r["url"] == f"{BASE}/chat" for r in ep.requests)
    # no persona that needs our environment reached the external agent
    assert "P05" not in {p.persona_id for p in plans_of(cid)}
    assert cli.main(["targets"]) == 0
    row = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("partner-07")).split()
    assert row[3] == "yes" and row[4] == "5"


@pytest.fixture
def env_mp():
    """A MonkeyPatch whose env is restored before the settings cache is cleared, so nothing leaks."""
    with pytest.MonkeyPatch.context() as mp:
        yield mp
    get_arena_settings.cache_clear()


def test_runbook_template_example_maps_their_api(db, monkeypatch, env_mp, capsys, tmp_path):
    """The YAML built in the runbook's template section sends the documented request and reads the documented reply."""
    (tmp_path / "targets").mkdir()
    (tmp_path / "targets" / "partner07.yaml").write_text(
        "session_mode: client_id\n"
        "env_allow: [TARGET_PARTNER07_TOKEN]\n"
        "send:\n"
        "  method: POST\n"
        "  path: /v1/conversations/{{ session_id }}/messages\n"
        '  headers: { Authorization: "Bearer {{ env.TARGET_PARTNER07_TOKEN }}" }\n'
        "  body: '{\"text\": {{ message | tojson }} }'\n"
        "  reply_jsonpath: $.output.text\n"
        "  ended_jsonpath: $.done\n",
        encoding="utf-8",
    )
    env_mp.setenv("ARENA_CONFIG_DIR", str(tmp_path))
    get_arena_settings.cache_clear()
    env_mp.setenv("TARGET_PARTNER07_TOKEN", "s3cret")
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.headers.get("authorization"), json.loads(req.read())))
        return httpx.Response(200, json={"output": {"text": "Hi, how can I help?"}, "done": False})

    mock_endpoint(monkeypatch, handler)
    assert cli.main(register_args("--config-file", "config/targets/partner07.yaml")) == 0
    assert "reply: Hi, how can I help?" in capsys.readouterr().out
    method, path, auth, body = seen[0]
    assert (method, auth, body) == ("POST", "Bearer s3cret", {"text": "Hello"})
    assert path.startswith("/v1/conversations/probe-") and path.endswith("/messages")


def test_register_stores_hostname_not_pinned_ip(db, monkeypatch, capsys):
    """Pinning rewrites only the connection URL; the stored base_url stays the registered hostname."""
    mock_endpoint(monkeypatch, Endpoint())
    assert cli.main(register_args()) == 0
    capsys.readouterr()
    t = run(repo.get_target("partner-07"))
    assert t.base_url == BASE and "93.184.216.34" not in t.base_url
