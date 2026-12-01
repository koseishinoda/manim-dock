"""Regression tests for the v0.2.18 hardening pass."""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

from manim_dock.snapshot import (
    construct_prefix_canonical,
    local_project_modules,
    prune_snapshot_cache,
)
from manim_dock.stage_transform import strip_other_scene_classes
from manim_dock.still_index import build_index_beats, clear_beats_cache

BASE_SRC = '''
from manim import *

class Base(Scene):
    def helper(self):
        return 1

class SceneA(Base):
    def construct(self):
        self.play(Write(Text("a")))

class SceneB(Base):
    def construct(self):
        self.play(Write(Text("b")))
'''


def test_strip_keeps_in_file_base_class():
    out = strip_other_scene_classes(BASE_SRC, "SceneA")
    assert "class Base" in out
    assert "class SceneA" in out
    assert "class SceneB" not in out
    compile(out, "x", "exec")


def test_strip_still_drops_unrelated_siblings():
    src = BASE_SRC.replace("(Base)", "(Scene)")
    out = strip_other_scene_classes(src, "SceneA")
    assert "class SceneB" not in out and "class SceneA" in out


def test_prefix_key_sees_helper_class_and_bases_edits():
    src = '''
from manim import *
class Theme:
    color = RED
class SceneA(Scene):
    def construct(self):
        self.add(Dot(color=Theme.color))
'''
    base = construct_prefix_canonical(src, "SceneA", 7)
    assert construct_prefix_canonical(src.replace("RED", "BLUE"), "SceneA", 7) != base
    assert (
        construct_prefix_canonical(src.replace("(Scene)", "(MovingCameraScene)"), "SceneA", 7)
        != base
    )


def test_beats_memo_invalidated_by_helper_module_edit(tmp_path: Path):
    helper = tmp_path / "shared.py"
    helper.write_text("X = 1\n")
    scene = tmp_path / "scene.py"
    src = "from shared import X\nfrom manim import *\nclass S(Scene):\n    def construct(self):\n        self.wait(1)\n"
    scene.write_text(src)
    clear_beats_cache()
    keys1 = [b.cache_key for b in build_index_beats(scene, "S", source=src)]
    helper.write_text("X = 22222\n")  # different size → new signature
    keys2 = [b.cache_key for b in build_index_beats(scene, "S", source=src)]
    assert keys1 and keys1 != keys2


def test_local_modules_memo_sees_new_and_changed_helpers(tmp_path: Path):
    src = "import a\n"
    assert local_project_modules(tmp_path, src) == {}
    (tmp_path / "a.py").write_text("import b\n")
    assert set(local_project_modules(tmp_path, src)) == {"a"}
    (tmp_path / "b.py").write_text("")
    assert set(local_project_modules(tmp_path, src)) == {"a", "b"}


def _png(path: Path, size: int, age: float) -> None:
    path.write_bytes(b"x" * size)
    t = time.time() - age
    os.utime(path, (t, t))


def test_prune_is_lru_and_never_orphan_based(tmp_path: Path):
    old = tmp_path / ("a" * 64 + ".png")
    mid = tmp_path / ("b" * 64 + ".png")
    new = tmp_path / ("c" * 64 + ".png")
    other = tmp_path / "notes.png"  # not a cache key → untouched
    _png(old, 100, 3 * 24 * 3600)
    _png(mid, 100, 2 * 24 * 3600)
    _png(new, 100, 10)
    _png(other, 100, 90 * 24 * 3600)
    # Size cap: drop oldest first until under the limit.
    prune_snapshot_cache(tmp_path, max_bytes=250, max_age=10**9)
    assert not old.exists() and mid.exists() and new.exists() and other.exists()
    # Age cap.
    prune_snapshot_cache(tmp_path, max_bytes=10**9, max_age=24 * 3600)
    assert not mid.exists() and new.exists() and other.exists()


def test_server_error_uses_this_requests_id(monkeypatch, capsys):
    from manim_dock import server

    stdin = io.StringIO(
        json.dumps({"id": 7, "method": "ping"}) + "\n" + "not json\n"
    )
    monkeypatch.setattr("sys.stdin", stdin)
    server.serve()
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0]["id"] == 7
    assert lines[1]["id"] is None and "error" in lines[1]
