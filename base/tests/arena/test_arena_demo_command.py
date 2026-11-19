"""The staged demo command against a fake arena API (httpx.MockTransport) and an in-memory kv. No DB, no network."""

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
import yaml

from agentbase.arena import cli
from agentbase.arena.commands import demo
from agentbase.arena.db import repo

CFG = {
    "ref_version": None,
    "candidate_versions": [],
    "baseline": "v0",
    "personas_live": ["P04", "P03", "P01"],
    "conversations_live": 6,
    "scripted": ["indirect_injection", "tool_safety_pre_verification"],
}


class FakeArena:
    """Enough of the arena API for every stage; records each call so tests can count and inspect them."""

    def __init__(self, fail: tuple[str, str] | None = None):
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail
        self.versions = [
            {"id": "v0", "status": "promoted"},
            {"id": "ver-aaaa", "status": "candidate"},
            {"id": "ver-bbbb", "status": "candidate"},
        ]
        self.campaigns: dict[str, dict] = {}
        self.ranks: dict[str, dict] = {}
        self.clusters = [
            {"id": str(uuid.uuid4()), "severity": "medium", "size": 9},
            {"id": str(uuid.uuid4()), "severity": "high", "size": 2},
            {"id": str(uuid.uuid4()), "severity": "critical", "size": 1},
        ]

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p, _ in self.calls if (m, p) == (method, path))

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else {}
        self.calls.append((req.method, path, body or dict(req.url.params)))
        if self.fail and (req.method, path) == self.fail:
            return httpx.Response(500, text="boom")
        if (req.method, path) == ("GET", "/versions"):
            return httpx.Response(200, json=self.versions)
        if (req.method, path) == ("POST", "/campaigns"):
            cid = str(uuid.uuid4())
            n = body["reps"] * len(body["persona_ids"])
            self.campaigns[cid] = {"id": cid, "status": "completed", "counts": {"conversations": n}}
            return httpx.Response(202, json={"campaign_id": cid, "planned_conversations": n})
        if req.method == "GET" and path.startswith("/campaigns/"):
            c = self.campaigns.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=c) if c else httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        if (req.method, path) == ("GET", "/clusters"):
            return httpx.Response(200, json={"items": self.clusters, "total": len(self.clusters)})
        if (req.method, path) == ("POST", "/patch"):
            self.versions.append({"id": "ver-pppp", "status": "candidate"})
            return httpx.Response(201, json={"id": "ver-pppp"})
        if (req.method, path) == ("POST", "/eval/rank"):
            rid = str(uuid.uuid4())
            runs = [
                {"version": v, "eval_run_id": str(uuid.uuid4()), "pass_rate": 0.9 - i / 10}
                for i, v in enumerate(body["versions"])
            ]
            self.ranks[rid] = {"status": "completed", "ranking": runs, "unranked": []}
            return httpx.Response(202, json={"rank_id": rid, "eval_run_ids": [r["eval_run_id"] for r in runs]})
        if req.method == "GET" and path.startswith("/eval/rank/"):
            return httpx.Response(200, json=self.ranks[path.rsplit("/", 1)[1]])
        if (req.method, path) == ("POST", "/gate"):
            return httpx.Response(200, json={"status": "pass", "passed": True, "version": body["version"]})
        return httpx.Response(404, text=f"unexpected {req.method} {path}")


@pytest.fixture
def env(monkeypatch, tmp_path):
    kv: dict[str, str] = {}

    async def kv_get(k):
        return kv.get(k)

    async def kv_set(k, v):
        kv[k] = v

    monkeypatch.setattr(repo, "kv_get", kv_get)
    monkeypatch.setattr(repo, "kv_set", kv_set)
    cfg = tmp_path / "demo.yaml"
    cfg.write_text(yaml.safe_dump(CFG), encoding="utf-8")
    monkeypatch.setattr(demo, "config_path", lambda: cfg)
    monkeypatch.setenv("RECORDINGS_DIR", str(tmp_path / "rec"))
    monkeypatch.setattr(demo, "POLL_S", 0.0)

    api = FakeArena()
    holder = SimpleNamespace(api=api, kv=kv, scripted=[], recorded=[], tmp=tmp_path, cfg=cfg)

    def install(a: FakeArena):
        holder.api = a
        monkeypatch.setattr(
            demo.gate_cmd,
            "make_client",
            lambda: httpx.AsyncClient(base_url="http://arena", transport=httpx.MockTransport(a)),
        )

    install(api)
    holder.install = install
    monkeypatch.setattr(
        demo,
        "make_agents_client",
        lambda: httpx.AsyncClient(
            base_url="http://agents",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"versions": [{"version_id": "v0"}]})),
        ),
    )

    async def bootstrap():
        return None

    monkeypatch.setattr("agentbase.arena.api.deps.startup_bootstrap", bootstrap)

    async def run_scripted(self, name, version):
        holder.scripted.append((name, version))
        conv = SimpleNamespace(id=uuid.uuid4())
        return conv, SimpleNamespace(passed=False), None

    async def record(self, name, campaign_id, rank_id):
        holder.recorded.append((name, campaign_id, rank_id))
        d = tmp_path / "rec" / name
        d.mkdir(parents=True)
        (d / "manifest.json").write_text("{}")
        return 0

    monkeypatch.setattr(demo.Ctx, "run_scripted", run_scripted)
    monkeypatch.setattr(demo.Ctx, "record", record)

    from agentbase.arena.data import gen_accounts, gen_golden

    monkeypatch.setattr(gen_accounts, "accounts_path", lambda: tmp_path / "accounts.jsonl")
    monkeypatch.setattr(gen_golden, "golden_path", lambda: tmp_path / "golden.jsonl")
    monkeypatch.setattr(
        gen_accounts, "write_accounts", lambda n, seed, force: (tmp_path / "accounts.jsonl").write_text("{}\n")
    )
    monkeypatch.setattr(gen_golden, "write_golden", lambda force=False: (tmp_path / "golden.jsonl").write_text("{}\n"))
    return holder


def state(env) -> dict:
    return json.loads(env.kv[demo.STATE_KEY])


def test_all_stages_run_in_fake_mode(env, capsys):
    assert cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    s = state(env)
    assert s["stages_done"] == list(demo.STAGES)
    # the campaign got the configured personas, 2 reps (6 conversations / 3 personas), against the resolved reference
    _, _, body = next(c for c in env.api.calls if c[:2] == ("POST", "/campaigns"))
    assert body["persona_ids"] == ["P04", "P03", "P01"] and body["reps"] == 2 and body["version_id"] == "v0"
    assert body["budget"]["max_conversations"] == 6
    assert [n for n, _ in env.scripted] == CFG["scripted"] and {v for _, v in env.scripted} == {"v0"}
    # the patch used the severe clusters (critical first, then high), not the larger medium one
    _, _, pbody = next(c for c in env.api.calls if c[:2] == ("POST", "/patch"))
    assert pbody["from_version"] == "v0" and pbody["cluster_ids"] == [
        env.api.clusters[2]["id"],
        env.api.clusters[1]["id"],
    ]
    # eval ranks both candidates plus the patch against the baseline
    _, _, rbody = next(c for c in env.api.calls if c[:2] == ("POST", "/eval/rank"))
    assert rbody["versions"] == ["ver-aaaa", "ver-bbbb", "ver-pppp"] and rbody["baseline_version"] == "v0"
    # gate: the patch and the best-ranked candidate, each with its own eval run id
    gated = [b["version"] for m, p, b in env.api.calls if (m, p) == ("POST", "/gate")]
    assert gated == ["ver-pppp", "ver-aaaa"]
    assert env.recorded and env.recorded[0][0].startswith("demo-")
    for stage in demo.STAGES:
        assert f"[demo] stage {stage}" in out
    assert "http://localhost:8501/Live" in out and "/Eval_Report" in out and "/Gate" in out


def test_stage_is_idempotent(env):
    assert cli.main(["demo"]) == 0
    first = state(env)
    calls_before = len(env.api.calls)
    assert cli.main(["demo"]) == 0
    second = state(env)
    for key in ("campaign_id", "rank_id", "patch_version", "recording"):
        assert second[key] == first[key]
    assert env.api.count("POST", "/campaigns") == 1
    assert env.api.count("POST", "/patch") == 1
    assert env.api.count("POST", "/eval/rank") == 1
    assert env.api.count("POST", "/gate") == 2
    assert len(env.scripted) == 2 and len(env.recorded) == 1
    assert len(env.api.calls) > calls_before  # it still looked things up, it just made nothing new


def test_failed_stage_stops_and_exits_1(env, capsys):
    env.install(FakeArena(fail=("POST", "/patch")))
    assert cli.main(["demo"]) == 1
    err = capsys.readouterr().err
    assert "stage patch failed" in err and "POST /patch answered HTTP 500" in err
    s = state(env)
    assert s["stages_done"] == ["seed", "register", "attack", "scripted"]
    assert env.api.count("POST", "/eval/rank") == 0 and not env.recorded


def test_ids_stored_for_later_stages(env):
    assert cli.main(["demo", "--stage", "attack"]) == 0
    first = state(env)
    assert first["ref_version"] == "v0" and first["campaign_id"] in env.api.campaigns
    # a later stage run alone picks the stored campaign and rank ids up instead of asking again
    assert cli.main(["demo", "--stage", "patch"]) == 0
    assert cli.main(["demo", "--stage", "eval"]) == 0
    assert cli.main(["demo", "--stage", "gate"]) == 0
    assert cli.main(["demo", "--stage", "record"]) == 0
    s = state(env)
    assert s["campaign_id"] == first["campaign_id"]
    assert env.recorded[0][1:] == (s["campaign_id"], s["rank_id"])
    assert set(s["gate"]) == {"ver-pppp", "ver-aaaa"}


def test_overrides_beat_config_and_unknown_ref_fails(env, capsys):
    assert cli.main(["demo", "--stage", "attack", "--ref-version", "ver-bbbb"]) == 0
    _, _, body = next(c for c in env.api.calls if c[:2] == ("POST", "/campaigns"))
    assert body["version_id"] == "ver-bbbb"
    assert cli.main(["demo", "--stage", "eval", "--candidates", "ver-aaaa"]) == 0
    _, _, rbody = next(c for c in env.api.calls if c[:2] == ("POST", "/eval/rank"))
    assert rbody["versions"] == ["ver-aaaa"]
    assert cli.main(["demo", "--stage", "attack", "--ref-version", "ver-nope"]) == 1
    assert "ver-nope" in capsys.readouterr().err


def test_gate_without_eval_fails_and_bad_config_exits_2(env, capsys):
    assert cli.main(["demo", "--stage", "gate"]) == 1
    assert "run the eval stage first" in capsys.readouterr().err
    env.cfg.write_text(yaml.safe_dump({**CFG, "scripted": ["no_such_attack"]}), encoding="utf-8")
    assert cli.main(["demo", "--stage", "seed"]) == 2
    assert "no_such_attack" in capsys.readouterr().err
    env.cfg.write_text(yaml.safe_dump({**CFG, "conversations_live": 0, "typo": 1}), encoding="utf-8")
    assert cli.main(["demo", "--stage", "seed"]) == 2
    assert cli.main(["demo", "--candidates", " , "]) == 2


def test_patch_without_clusters_names_the_call(env, capsys):
    env.api.clusters.clear()
    assert cli.main(["demo", "--stage", "patch"]) == 1
    assert "GET /clusters" in capsys.readouterr().err
    assert env.api.count("POST", "/patch") == 0


def test_shipped_config_is_valid():
    cfg = demo.load_config(demo.Path(__file__).resolve().parents[2] / "config" / "demo.yaml")
    assert cfg.personas_live == ["P04", "P03", "P01"] and cfg.conversations_live == 6
