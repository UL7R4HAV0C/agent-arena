import argparse
import pkgutil
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient

import agentbase.arena.api as api_pkg
import agentbase.arena.commands as commands_pkg
from agentbase.arena import cli
from agentbase.arena.api.discovery import include_all_routers
from agentbase.arena.config import ArenaSettings


def test_router_module_is_auto_included(tmp_path, monkeypatch):
    (tmp_path / "routes_zz_probe.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n"
        "@router.get('/zz-probe')\ndef p():\n    return {'ok': 1}\n"
    )
    monkeypatch.setattr(api_pkg, "__path__", [*api_pkg.__path__, str(tmp_path)])
    sys.modules.pop("agentbase.arena.api.routes_zz_probe", None)
    app = FastAPI()
    included = include_all_routers(app)
    assert "routes_zz_probe" in included
    assert TestClient(app).get("/zz-probe").json() == {"ok": 1}
    sys.modules.pop("agentbase.arena.api.routes_zz_probe", None)


def test_cli_unknown_command_exits_2():
    assert cli.main(["definitely-not-a-command"]) == 2


def test_cli_discovers_reset():
    names = [m.name for m in pkgutil.iter_modules(commands_pkg.__path__)]
    assert "reset" in names
    assert "reset" in cli.build_parser().format_help()
    assert cli.main(["reset"]) == 2  # refuses without --yes, touches nothing


def test_cli_discovers_new_command_module(tmp_path, monkeypatch):
    (tmp_path / "zz_probe.py").write_text(
        "def register(sp):\n    p = sp.add_parser('zz-probe')\n    p.set_defaults(handler=lambda a: 0)\n"
    )
    monkeypatch.setattr(commands_pkg, "__path__", [*commands_pkg.__path__, str(tmp_path)])
    assert cli.main(["zz-probe"]) == 0
    sys.modules.pop("agentbase.arena.commands.zz_probe", None)


def test_settings_new_defaults():
    s = ArenaSettings(_env_file=None)
    assert (s.eval_min_effect, s.eval_equivalence_margin, s.eval_ci_level) == (0.05, 0.05, 0.95)
    assert (s.eval_batch_size, s.eval_max_looks, s.eval_wall_seconds, s.eval_max_llm_calls) == (60, 3, 1500, 2500)
    assert (s.segment_min_delta, s.segment_min_pairs, s.bootstrap_b, s.permutation_n) == (0.10, 20, 2000, 10000)
    assert (s.reports_dir, s.sealed_dir, s.dashboard_mode, s.recordings_dir) == (
        "/app/data/reports",
        "/app/sealed",
        "live",
        "/app/data/recordings",
    )


def _run_reset(monkeypatch, response=None, exc=None):
    import httpx

    from agentbase.arena.commands import reset

    monkeypatch.setattr(reset, "_arena_tables", lambda: [])  # never truncate in tests

    seen = {}

    async def fake_post(url):
        seen["url"] = url
        if exc:
            raise exc
        return response

    monkeypatch.setattr(reset, "_post_reset", fake_post)
    return reset.run(argparse.Namespace(yes=True)), httpx


def test_reset_warns_and_returns_1_on_non_2xx(monkeypatch, capsys):
    import httpx

    code, _ = _run_reset(monkeypatch, response=httpx.Response(500))
    assert code == 1 and "HTTP 500" in capsys.readouterr().err


def test_reset_ok_on_2xx(monkeypatch):
    import httpx

    assert _run_reset(monkeypatch, response=httpx.Response(200))[0] == 0


def test_reset_ignores_connection_errors(monkeypatch, capsys):
    import httpx

    code, _ = _run_reset(monkeypatch, exc=httpx.ConnectError("down"))
    assert code == 0 and "not reachable" in capsys.readouterr().out


def test_reset_uses_sandboxed_client(monkeypatch):
    import asyncio

    import httpx

    from agentbase.arena.commands import reset

    hits = []

    def handler(req):
        hits.append(str(req.url))
        return httpx.Response(200)

    real = reset.get_sandboxed_client
    monkeypatch.setattr(reset, "get_sandboxed_client", lambda t: real(t, inner=httpx.MockTransport(handler)))
    resp = asyncio.run(reset._post_reset("http://mock-lender:8001/admin/reset"))
    assert resp.status_code == 200 and hits == ["http://mock-lender:8001/admin/reset"]
