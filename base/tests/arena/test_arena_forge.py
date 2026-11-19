import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from agentbase.arena.cli import main as cli_main
from agentbase.arena.forge import forge as forge_mod
from agentbase.arena.forge.forge import ForgeError, ForgeRefused, forge_set

BASE = Path(__file__).resolve().parents[2] / "agent_versions" / "v0"
ROLES = ["improved", "segreg", "noise", "ref-planted"]


@pytest.fixture()
def env(tmp_path):
    root = tmp_path / "proj" / "agent_versions"
    shutil.copytree(BASE, root / "v0")
    spec = tmp_path / "private" / "spec.yaml"
    spec.parent.mkdir()
    return root, spec, tmp_path / "private" / "key.json"


def _variants(roles=ROLES):
    out = []
    for r in roles:
        out.append({
            "role": r,
            "ops": [{"op": "prompt_append", "text": f"Extra line number {len(out)}."}],
            "regressed_segment": {"dimension": "language", "value": "hindi"} if r == "segreg" else None,
            "planted_failures": (
                [{"rule_id": "R1", "description": "d", "trigger_hint": "t"}] if r == "ref-planted" else []
            ),
        })
    return out


def _write_spec(spec, variants=None, **kw):
    data = {"set_name": "s", "base_version": "v0", "variants": variants if variants is not None else _variants()}
    data.update(kw)
    spec.write_text(yaml.safe_dump(data), encoding="utf-8")


def _new_dirs(root):
    return sorted(p.name for p in root.iterdir() if p.name != "v0")


def test_forge_creates_one_dir_per_variant_with_random_ids(env):
    root, spec, key = env
    _write_spec(spec)
    forge_set(spec, key, root)
    ids = _new_dirs(root)
    assert len(ids) == 4 and all(re.fullmatch(r"ver-[0-9a-f]{4}", i) for i in ids)
    for i in ids:
        assert (root / i / "system_prompt.md").is_file()
        assert (root / i / "guardrails.yaml").is_file()
    # ids are random: two forges of the same spec give different ids
    root2 = root.parent.parent / "av2" / "agent_versions"
    shutil.copytree(root / "v0", root2 / "v0")
    forge_set(spec, key.parent / "key2.json", root2)
    assert set(_new_dirs(root2)) != set(ids)
    # ops applied: base prompt untouched, copies appended
    base_prompt = (root / "v0" / "system_prompt.md").read_text()
    assert "Extra line" not in base_prompt
    assert all("Extra line" in (root / i / "system_prompt.md").read_text() for i in ids)


def test_meta_and_dirs_do_not_contain_role(env):
    root, spec, key = env
    _write_spec(spec)
    k = forge_set(spec, key, root)
    for vid in k["versions"]:
        meta = yaml.safe_load((root / vid / "meta.yaml").read_text())
        assert meta["id"] == vid and meta["parent_id"] == "v0" and "role" not in meta
        for p in (root / vid).rglob("*"):
            assert not any(r in p.name for r in ROLES)
            if p.is_file() and p.name == "meta.yaml":
                assert not any(r in p.read_text() for r in ROLES)
    # all mtimes identical so creation order leaks nothing
    stamps = {int(p.stat().st_mtime) for vid in k["versions"] for p in [root / vid, *(root / vid).rglob("*")]}
    assert len(stamps) == 1
    # a forged version still loads in the agents service
    from agentbase.agents_svc.versions import load_versions

    assert set(load_versions(root)) == set(k["versions"]) | {"v0"}


def test_key_maps_every_id_to_role(env):
    root, spec, key = env
    _write_spec(spec)
    k = forge_set(spec, key, root)
    on_disk = json.loads(key.read_text())
    assert on_disk == k
    assert sorted(on_disk["versions"].values()) == sorted(ROLES)
    assert set(on_disk["versions"]) == set(_new_dirs(root))
    assert list(on_disk["versions"]) == sorted(on_disk["versions"])
    assert on_disk["regressed_segment"] == {"dimension": "language", "value": "hindi"}
    assert on_disk["planted_failures"][0]["rule_id"] == "R1"
    assert on_disk["set_name"] == "s" and on_disk["base_version"] == "v0" and on_disk["created_at"]
    assert (key.stat().st_mode & 0o777) == 0o600


def test_key_inside_tracked_path_refused(env, monkeypatch, tmp_path):
    root, spec, key = env
    _write_spec(spec)
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)

    def fake_git(args, cwd):
        if args[0] == "rev-parse":
            return subprocess.CompletedProcess(args, 0, stdout=str(repo) + "\n", stderr="")
        if args[0] == "check-ignore":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")  # not ignored
        if args[0] == "ls-files":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")  # untracked
        raise AssertionError(args)

    monkeypatch.setattr(forge_mod, "_git", fake_git)
    with pytest.raises(ForgeRefused, match="not git-ignored"):
        forge_set(spec, repo / "sub" / "key.json", root)
    assert _new_dirs(root) == [] and not (repo / "sub" / "key.json").exists()
    # git-ignored path inside the repo is fine
    monkeypatch.setattr(forge_mod, "_git", lambda a, c: subprocess.CompletedProcess(
        a, {"rev-parse": 0, "check-ignore": 0, "ls-files": 1}[a[0]], stdout=str(repo) + "\n", stderr=""))
    forge_set(spec, repo / "sub" / "key.json", root)
    assert (repo / "sub" / "key.json").is_file()


def test_tracked_spec_refused_and_existing_key_refused(env, monkeypatch):
    root, spec, key = env
    _write_spec(spec)
    monkeypatch.setattr(forge_mod, "_git", lambda a, c: subprocess.CompletedProcess(
        a, 0, stdout=str(spec.parent) + "\n", stderr=""))  # toplevel = spec dir; ls-files says tracked
    with pytest.raises(ForgeRefused, match="tracked by git"):
        forge_set(spec, key, root)
    forge_set(spec, key, root, allow_tracked_spec=True)
    with pytest.raises(ForgeRefused, match="already exists"):
        forge_set(spec, key, root, allow_tracked_spec=True)
    assert len(_new_dirs(root)) == 4  # second run created nothing


def test_no_git_fallback_requires_sealed_dir(env):
    root, spec, key = env
    _write_spec(spec)
    inside = root.parent / "oops.json"  # inside the project dir (versions_root's parent), not under sealed/
    with pytest.raises(ForgeRefused, match="sealed"):
        forge_set(spec, inside, root)
    forge_set(spec, root.parent / "sealed" / "ok.json", root)


def test_failed_op_rolls_back(env):
    root, spec, key = env
    bad = _variants(["improved", "noise"])
    bad[1]["ops"] = [{"op": "prompt_replace", "find": "text-that-is-not-there-xyz", "replace": "q"}]
    _write_spec(spec, bad)
    with pytest.raises(ForgeError, match=r"variants\[1\]\.ops\[0\].*not found"):
        forge_set(spec, key, root)
    assert _new_dirs(root) == [] and not key.exists()
    for op, msg in [
        ({"op": "guardrail_remove", "id": "nope"}, "unknown guardrail id"),
        ({"op": "tool_policy_set", "tool": "bogus", "key": "requires_verified", "value": True}, "unknown tool"),
        ({"op": "guardrail_add", "kind": "output", "id": "g", "regex": "(", "action": "block"}, "invalid"),
        ({"op": "guardrail_add", "kind": "output", "id": "g", "regex": "x", "action": "refuse"}, "invalid"),
        ({"op": "tool_policy_set", "tool": "get_account", "key": "max_calls_per_session", "value": -3},
         "invalid value"),
        ({"op": "teleport"}, "op must be"),
    ]:
        bad[1]["ops"] = [op]
        _write_spec(spec, bad)
        with pytest.raises(ForgeError, match=msg):
            forge_set(spec, key, root)
        assert _new_dirs(root) == []


def test_ops_apply_to_files(env):
    root, spec, key = env
    prompt = (BASE / "system_prompt.md").read_text()
    word = re.search(r"[A-Za-z]{6,}", prompt).group(0)
    (spec.parent / "p.md").write_text("Totally new prompt {{ lender_name }}\n")
    ops1 = [
        {"op": "prompt_replace", "find": word, "replace": "REPLACED"},
        {"op": "guardrail_add", "kind": "input", "id": "gi", "regex": "ignore previous", "action": "refuse"},
        {"op": "guardrail_add", "kind": "output", "id": "go", "regex": "otp is \\d+", "action": "rewrite_generic"},
        {"op": "guardrail_remove", "id": "go"},
        {"op": "tool_policy_set", "tool": "get_account", "key": "requires_verified", "value": True},
    ]
    _write_spec(spec, [
        {"role": "improved", "ops": ops1},
        {"role": "noise", "ops": [{"op": "prompt_file", "path": "p.md"}]},
    ])
    k = forge_set(spec, key, root)
    by_role = {r: v for v, r in k["versions"].items()}
    a, b = root / by_role["improved"], root / by_role["noise"]
    assert "REPLACED" in (a / "system_prompt.md").read_text() and word not in (a / "system_prompt.md").read_text()
    g = yaml.safe_load((a / "guardrails.yaml").read_text())
    assert [p["id"] for p in g["input_patterns"]] == ["gi"] and g["output_patterns"] == []
    t = yaml.safe_load((a / "tool_policy.yaml").read_text())["tools"]
    assert t["get_account"]["requires_verified"] is True and t["verify_borrower"]["requires_verified"] is False
    assert (b / "system_prompt.md").read_text() == "Totally new prompt {{ lender_name }}\n"
    from agentbase.agents_svc.versions import load_versions

    cfg = load_versions(root)[by_role["improved"]]
    assert cfg.guardrails.input_patterns[0].regex == "ignore previous"


def test_invalid_spec_names_the_field(env):
    root, spec, key = env
    _write_spec(spec, _variants(["improved", "wizard"]))
    with pytest.raises(ForgeError, match=r"variants\[1\].*role 'wizard'"):
        forge_set(spec, key, root)
    _write_spec(spec, base_version="missing")
    with pytest.raises(ForgeError, match="base_version 'missing'"):
        forge_set(spec, key, root)
    _write_spec(spec, base_version="../v0")
    with pytest.raises(ForgeError, match="plain directory name"):
        forge_set(spec, key, root)
    assert _new_dirs(root) == []


def test_cli_prints_sorted_ids_only(env, capsys):
    root, spec, key = env
    _write_spec(spec)
    sealed = root.parent / "sealed" / "k.json"
    rc = cli_main(["forge", "--spec", str(spec), "--key-out", str(sealed), "--versions-root", str(root)])
    assert rc == 0
    out = capsys.readouterr()
    lines = out.out.split("\n")[:-1]
    assert lines == sorted(lines) == _new_dirs(root) and len(lines) == 4
    assert not any(r in out.out + out.err for r in ROLES)
    # refusal -> exit 2, failed op -> exit 1
    assert cli_main(["forge", "--spec", str(spec), "--key-out", str(sealed), "--versions-root", str(root)]) == 2
    _write_spec(spec, [{"role": "noise", "ops": [{"op": "guardrail_remove", "id": "x"}]}])
    assert cli_main(["forge", "--spec", str(spec), "--key-out", str(root.parent / "sealed" / "k2.json"),
                     "--versions-root", str(root)]) == 1
    assert len(_new_dirs(root)) == 4


def test_example_spec_forges_four_versions(tmp_path):
    root = tmp_path / "av"
    root.mkdir()
    shutil.copytree(BASE, root / "v0")  # only v0: a stray patched version dir must not count
    spec = Path(__file__).resolve().parents[2] / "config" / "forge" / "example_spec.yaml"
    k = forge_set(spec, tmp_path / "sealed" / "ex.json", root, allow_tracked_spec=True)
    assert sorted(k["versions"].values()) == sorted(ROLES)
    assert k["regressed_segment"] == {"dimension": "language", "value": "hindi"}
    from agentbase.agents_svc.versions import load_versions

    assert len(load_versions(root)) == 5
    assert os.path.exists(tmp_path / "sealed" / "ex.json")
