import os

import pytest
from jinja2 import UndefinedError

from agentbase.arena.errors import PromptPathError
from agentbase.arena.prompts.loader import PromptLoader


def _bump(path, ns=2_000_000_000):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + ns))


def test_render_substitutes_variables(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.md").write_text("Hello {{ who }}\n")
    r = PromptLoader(tmp_path).render("a/x.md", who="world")
    assert r.text == "Hello world\n"
    assert r.name == "a/x.md"
    assert r.source_hash.startswith("sha256:")


def test_missing_variable_raises(tmp_path):
    (tmp_path / "x.md").write_text("Hello {{ who }}")
    with pytest.raises(UndefinedError):
        PromptLoader(tmp_path).render("x.md")


def test_hot_reload_on_mtime_change(tmp_path):
    f = tmp_path / "x.md"
    f.write_text("one")
    loader = PromptLoader(tmp_path)
    assert loader.render("x.md").text == "one"
    f.write_text("two")
    _bump(f)
    assert loader.render("x.md").text == "two"


def test_path_traversal_rejected(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "secret.md").write_text("s")
    loader = PromptLoader(root)
    for bad in ("../secret.md", str(tmp_path / "secret.md"), "missing.md"):
        with pytest.raises(PromptPathError):
            loader.render(bad)


def test_hash_changes_with_source(tmp_path):
    f = tmp_path / "x.md"
    f.write_text("one")
    loader = PromptLoader(tmp_path)
    h1 = loader.source_hash("x.md")
    f.write_text("two")
    _bump(f)
    assert loader.source_hash("x.md") != h1


def test_load_yaml(tmp_path):
    (tmp_path / "p.yaml").write_text("a: 1\nb: [x, y]\n")
    assert PromptLoader(tmp_path).load_yaml("p.yaml") == {"a": 1, "b": ["x", "y"]}
