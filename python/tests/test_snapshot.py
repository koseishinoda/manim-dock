"""Tests for Manim Stage snapshot transform + cache (Phase 12)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from manim_dock.snapshot import (
    inject_early_exit,
    inject_still_saves_and_early_exit,
    snapshot_at_line,
    snapshot_cache_key,
)
from manim_dock.stage_transform import (
    apply_animation_end_state,
    discover_focus_sections,
    elide_unfocused_section_bodies,
    resolve_stage_elide_section,
    section_name_at_line,
    stage_fast_play_patches,
    strip_other_scene_classes,
    strip_prior_section_animations,
)

FOCUS_SAMPLE = '''
from manim import *

class Demo(Scene):
    def construct(self):
        hdr = Text("H")
        self.add(hdr)
        self.next_section("Alpha")
        a = MathTex(r"a")
        self.play(FadeIn(a))
        def replace_panel(new_panel):
            self.play(FadeIn(new_panel))
        self.next_section("Beta")
        b = MathTex(r"b")
        self.play(FadeIn(b))
        self.focus()
        self.next_section("Gamma")
        g = MathTex(r"g")
        self.play(FadeIn(g))
'''


SAMPLE = '''
from manim import *

class Demo(Scene):
    def construct(self):
        title = Text("Hello")
        self.play(Write(title))
        self.wait(0.5)
        self.play(FadeOut(title))
'''


def test_inject_after_write_line():
    lines = SAMPLE.splitlines()
    write_line = next(i for i, line in enumerate(lines, 1) if "Write(title)" in line)
    out = inject_early_exit(SAMPLE, write_line)
    assert "EndSceneEarlyException" in out
    assert "raise EndSceneEarlyException()" in out
    # Raise must appear after Write, before wait.
    raise_i = out.index("raise EndSceneEarlyException()")
    write_i = out.index("Write(title)")
    wait_i = out.index("self.wait")
    assert write_i < raise_i < wait_i


def test_inject_preserves_future_import_first():
    source = '''"""Doc."""
from __future__ import annotations
from manim import *

class Demo(Scene):
    def construct(self):
        self.play(Write(Text("x")))
'''
    out = inject_early_exit(source, 8)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    # Docstring may be unparsed as a string expr first.
    future_i = next(i for i, ln in enumerate(lines) if ln.startswith("from __future__"))
    early_i = next(i for i, ln in enumerate(lines) if "EndSceneEarlyException" in ln and ln.startswith("from "))
    assert future_i < early_i
    compile(out, "<inject>", "exec")


def test_inject_at_construct_start_when_line_zero():
    out = inject_early_exit(SAMPLE, 0)
    construct = out.split("def construct")[1]
    body_start = construct.index(":") + 1
    head = construct[body_start : body_start + 120]
    assert "raise EndSceneEarlyException()" in head


SHORT_THEN_OTHER = '''
from manim import *

class Demo_FeedbackLoop2(Scene):
    def construct(self):
        diagram = Text("loop")
        self.add(diagram)
        self.wait(1)

class Scene1_TheQuestion(Scene):
    def construct(self):
        self.wait(0.1)
'''


def test_inject_on_last_line_of_class_stays_inside_construct():
    """Cursor on last construct stmt (same end_lineno as ClassDef) must not
    inject at module scope between classes."""
    lines = SHORT_THEN_OTHER.splitlines()
    wait_line = next(
        i for i, line in enumerate(lines, 1) if line.strip() == "self.wait(1)"
    )
    out = inject_early_exit(SHORT_THEN_OTHER, wait_line, scene_name="Demo_FeedbackLoop2")
    compile(out, "<inject>", "exec")

    other_i = out.index("class Scene1_TheQuestion")
    raise_i = out.index("raise EndSceneEarlyException()")
    assert raise_i < other_i

    # Raise must be indented (inside construct), not module-level.
    raise_line = next(
        ln for ln in out.splitlines() if "raise EndSceneEarlyException()" in ln
    )
    assert raise_line.startswith(" "), f"expected indented raise, got {raise_line!r}"
    assert not raise_line.startswith("raise "), "module-level raise is a Stage crash"


CLASS_ATTR_SCENE = '''
from manim import *

class Demo(Scene):
    title_text = "Hello"
    """scene docstring / multi-line string decoy"""

    def construct(self):
        title = Text(self.title_text)
        self.play(Write(title))
        self.wait(0.5)
'''


def test_inject_on_class_attribute_goes_to_construct_start():
    lines = CLASS_ATTR_SCENE.splitlines()
    attr_line = next(i for i, line in enumerate(lines, 1) if "title_text" in line)
    out = inject_early_exit(CLASS_ATTR_SCENE, attr_line, scene_name="Demo")
    compile(out, "<inject>", "exec")

    # Must not sit in the class body before def construct.
    before_construct, _, after = out.partition("def construct")
    assert "raise EndSceneEarlyException()" not in before_construct
    assert "raise EndSceneEarlyException()" in after

    construct_body = after.split(":", 1)[1]
    # First executable line of construct should be the raise.
    body_lines = [ln for ln in construct_body.splitlines() if ln.strip()]
    assert body_lines[0].strip() == "raise EndSceneEarlyException()"
    raise_line = body_lines[0]
    assert raise_line.startswith(" "), f"expected indented raise, got {raise_line!r}"


MULTILINE_PLAY = '''
from manim import *

class Demo(Scene):
    def construct(self):
        title = Text("Hello")
        self.play(
            Write(title),
            run_time=2,
        )
        self.wait(0.5)
'''


def test_inject_on_first_line_of_multiline_runs_full_statement():
    """Cursor on the opening line of a multi-line call → still after that call."""
    lines = MULTILINE_PLAY.splitlines()
    play_line = next(i for i, line in enumerate(lines, 1) if "self.play(" in line)
    # Sanity: statement spans past the cursor line.
    assert any(
        i > play_line and "run_time" in line for i, line in enumerate(lines, 1)
    )
    out = inject_early_exit(MULTILINE_PLAY, play_line, scene_name="Demo")
    compile(out, "<inject>", "exec")
    raise_i = out.index("raise EndSceneEarlyException()")
    play_i = out.index("self.play(")
    wait_i = out.index("self.wait")
    assert play_i < raise_i < wait_i
    # Must include the closing of the multi-line call before the raise.
    assert "run_time" in out[play_i:raise_i]


def test_inject_mid_multiline_statement_still_after_full_call():
    lines = MULTILINE_PLAY.splitlines()
    mid = next(i for i, line in enumerate(lines, 1) if "Write(title)" in line)
    out = inject_early_exit(MULTILINE_PLAY, mid, scene_name="Demo")
    raise_i = out.index("raise EndSceneEarlyException()")
    wait_i = out.index("self.wait")
    assert "run_time" in out[:raise_i]
    assert raise_i < wait_i


def test_cache_key_stable_and_sensitive():
    a = snapshot_cache_key(SAMPLE, "Demo", 12, quality="l")
    b = snapshot_cache_key(SAMPLE, "Demo", 12, quality="l")
    assert a == b
    assert a != snapshot_cache_key(SAMPLE, "Demo", 13, quality="l")
    # Trailing whitespace / blank line after construct must not thrash the key.
    assert a == snapshot_cache_key(SAMPLE + "\n", "Demo", 12, quality="l")
    assert a != snapshot_cache_key(SAMPLE, "Other", 12, quality="l")


def test_local_import_fingerprint_is_transitive(tmp_path: Path):
    """style.py imported only via shared.py still affects the cache key."""
    from manim_dock.snapshot import local_import_fingerprint

    style = tmp_path / "style.py"
    shared = tmp_path / "shared.py"
    scene = tmp_path / "lesson.py"
    style.write_text("MOTION = 1\n")
    shared.write_text("from style import MOTION\n")
    scene_src = "from shared import MOTION\n"
    scene.write_text(scene_src)

    fp1 = local_import_fingerprint(scene, scene_src)
    assert "shared.py" in fp1
    assert "style.py" in fp1

    style.write_text("MOTION = 2\n")
    fp2 = local_import_fingerprint(scene, scene_src)
    assert fp1 != fp2
    assert snapshot_cache_key(
        scene_src, "Demo", 1, file_path=scene
    ) != snapshot_cache_key(scene_src, "Demo", 1, file_path=scene, imports=fp1)


def test_evict_local_project_modules_drops_stale_helpers(tmp_path: Path):
    import sys

    from manim_dock.snapshot import evict_local_project_modules

    shared = tmp_path / "shared.py"
    shared.write_text("VALUE = 1\n")
    sys.path.insert(0, str(tmp_path))
    try:
        import shared as shared_mod  # type: ignore

        assert shared_mod.VALUE == 1
        assert "shared" in sys.modules
        removed = evict_local_project_modules(tmp_path, "from shared import VALUE\n")
        assert "shared" in removed
        assert "shared" not in sys.modules
    finally:
        sys.modules.pop("shared", None)
        try:
            sys.path.remove(str(tmp_path))
        except ValueError:
            pass


def test_cache_key_ignores_later_scene_and_suffix_edits():
    from manim_dock.snapshot import construct_prefix_canonical

    write_line = next(
        i for i, line in enumerate(SAMPLE.splitlines(), 1) if "Write(title)" in line
    )
    base = construct_prefix_canonical(SAMPLE, "Demo", write_line)
    # Edit after the Write play — wait duration — should change prefix at wait line
    # but not at the Write line if wait is after Write.
    edited_wait = SAMPLE.replace("self.wait(0.5)", "self.wait(1.5)")
    assert construct_prefix_canonical(edited_wait, "Demo", write_line) == base
    # Other scene class in the same file must not affect Demo's key.
    with_other = SAMPLE + "\n\nclass Other(Scene):\n    def construct(self):\n        self.wait(9)\n"
    assert construct_prefix_canonical(with_other, "Demo", write_line) == base
    assert snapshot_cache_key(SAMPLE, "Demo", write_line) == snapshot_cache_key(
        with_other, "Demo", write_line
    )


def test_snapshot_cache_hit_skips_manim(tmp_path: Path):
    key = snapshot_cache_key(
        SAMPLE, "Demo", 10, quality="l", file_path=tmp_path / "demo.py"
    )
    png = tmp_path / f"{key}.png"
    # Minimal valid PNG (1x1)
    png.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
        )
    )
    with patch("manim_dock.snapshot.subprocess.run") as run:
        with patch("manim_dock.snapshot._capture_inprocess", return_value=None):
            result = snapshot_at_line(
                tmp_path / "demo.py",
                "Demo",
                10,
                source=SAMPLE,
                cache_dir=tmp_path,
                prefer_inprocess=False,
            )
            run.assert_not_called()
    assert result.ok
    assert result.cached
    assert result.engine == "cache"
    assert result.png_path == str(png.resolve())
    assert result.width == 1
    assert result.height == 1


def test_snapshot_runs_manim_and_caches(tmp_path: Path):
    scene_file = tmp_path / "demo.py"
    scene_file.write_text(SAMPLE, encoding="utf-8")
    media_png = tmp_path / "media" / "images" / "Demo.png"
    media_png.parent.mkdir(parents=True)
    media_png.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d494844520000000200000002080600000072b60d"
            "240000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
        )
    )

    def fake_run(cmd, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        proc.stdout = f"File ready at '{media_png}'\n"
        proc.stderr = ""
        return proc

    with patch("manim_dock.snapshot.subprocess.run", side_effect=fake_run) as run:
        with patch(
            "manim_dock.snapshot.resolve_manim_cmd",
            return_value=["manim"],
        ):
            with patch("manim_dock.snapshot._capture_inprocess", return_value=None):
                result = snapshot_at_line(
                    scene_file,
                    "Demo",
                    10,
                    source=SAMPLE,
                    cache_dir=tmp_path / "cache",
                    prefer_inprocess=False,
                )
        assert run.called
        cmd = run.call_args.args[0]
        assert "-s" in cmd
        assert any(str(a).startswith("-q") for a in cmd)

    assert result.ok
    assert not result.cached
    assert result.engine == "cli"
    assert result.png_path
    cached = Path(result.png_path)
    assert cached.is_file()
    assert cached.parent == tmp_path / "cache"

    # Second call hits cache.
    with patch("manim_dock.snapshot.subprocess.run") as run2:
        again = snapshot_at_line(
            scene_file,
            "Demo",
            10,
            source=SAMPLE,
            cache_dir=tmp_path / "cache",
            prefer_inprocess=False,
        )
        run2.assert_not_called()
    assert again.ok and again.cached


def test_snapshot_timeout(tmp_path: Path):
    scene_file = tmp_path / "demo.py"
    scene_file.write_text(SAMPLE, encoding="utf-8")

    with patch(
        "manim_dock.snapshot.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["manim"], timeout=1),
    ):
        with patch(
            "manim_dock.snapshot.resolve_manim_cmd",
            return_value=["manim"],
        ):
            with patch("manim_dock.snapshot._capture_inprocess", return_value=None):
                result = snapshot_at_line(
                    scene_file,
                    "Demo",
                    10,
                    source=SAMPLE,
                    cache_dir=tmp_path / "cache",
                    timeout=1,
                    prefer_inprocess=False,
                )
    assert not result.ok
    assert "timed out" in (result.error or "")


def test_stage_fast_play_patches_restore_or_noop():
    """Patches must be uninstall-safe: restore CairoRenderer.play when Manim exists."""
    try:
        from manim.renderer.cairo_renderer import CairoRenderer
    except ImportError:
        with stage_fast_play_patches():
            pass
        return
    original = CairoRenderer.play
    with stage_fast_play_patches():
        assert CairoRenderer.play is not original
    assert CairoRenderer.play is original


def _end_state(make_anim, fast: bool):
    """Return (src_in_scene, dst_in_scene, n_mobjects) after one play()."""
    from manim import Scene, tempconfig

    out: dict = {}
    cfg = {
        "dry_run": True,
        "write_to_movie": False,
        "disable_caching": True,
        "verbosity": "ERROR",
        "progress_bar": "none",
        "preview": False,
    }

    class S(Scene):
        def construct(self):
            src, dst, anim = make_anim()
            self.add(src)
            self.play(anim(src, dst), run_time=0.1)
            out["r"] = (
                src in self.mobjects,
                dst in self.mobjects,
                len(self.mobjects),
            )

    with tempconfig(cfg):
        if fast:
            with stage_fast_play_patches():
                S().render()
        else:
            S().render()
    return out["r"]


def test_fast_end_state_matches_real_manim_for_fade_transforms():
    try:
        from manim import (
            Circle,
            FadeTransform,
            FadeTransformPieces,
            ReplacementTransform,
            Square,
            Transform,
            Triangle,
            VGroup,
        )
    except ImportError:
        return

    cases = {
        "group2->triangle": lambda a: (
            VGroup(Square(), Circle()),
            Triangle(),
            a,
        ),
        "square->circle": lambda a: (Square(), Circle(), a),
        "group2->group1": lambda a: (
            VGroup(Square(), Circle()),
            VGroup(Triangle()),
            a,
        ),
    }
    for anim in (
        FadeTransform,
        FadeTransformPieces,
        ReplacementTransform,
        Transform,
    ):
        for name, mk in cases.items():
            fast = _end_state(lambda: mk(anim), True)
            real = _end_state(lambda: mk(anim), False)
            assert fast == real, (anim.__name__, name, fast, real)
    # FadeTransform specifically: source gone, target in, exactly one mobject.
    assert _end_state(lambda: cases["square->circle"](FadeTransform), True) == (
        False,
        True,
        1,
    )


def test_fast_end_state_transform_from_copy_keeps_target():
    """TransformFromCopy(src, dst): src stays, dst appears intact (reversed Transform)."""
    try:
        from manim import Circle, Square, TransformFromCopy
    except ImportError:
        return
    import numpy as np
    from manim import Scene, tempconfig

    def run(fast: bool):
        out: dict = {}

        class S(Scene):
            def construct(self):
                src = Square().shift([-2, 0, 0])
                dst = Circle().shift([2, 0, 0])
                self.add(src)
                self.play(TransformFromCopy(src, dst), run_time=0.1)
                out["r"] = (
                    src in self.mobjects,
                    dst in self.mobjects,
                    len(self.mobjects),
                    np.round(dst.get_center(), 3).tolist(),
                    len(dst.points),
                )

        cfg = {"dry_run": True, "write_to_movie": False, "disable_caching": True,
               "verbosity": "ERROR", "progress_bar": "none", "preview": False}
        with tempconfig(cfg):
            if fast:
                with stage_fast_play_patches():
                    S().render()
            else:
                S().render()
        return out["r"]

    fast, real = run(True), run(False)
    assert fast == real, (fast, real)
    assert fast[1] is True


def test_fast_end_state_matches_real_manim_for_removers_and_groups():
    """Uncreate/Unwrite/remover=True/FocusOn/Succession/Swap end states match Manim."""
    try:
        import manim as m
    except ImportError:
        return
    import numpy as np
    from manim import Scene, tempconfig

    cases = {
        "uncreate": lambda a, b: m.Uncreate(a),
        "unwrite": lambda a, b: m.Unwrite(a),
        "create_remover": lambda a, b: m.Create(a, remover=True),
        "write_reverse_remover": lambda a, b: m.Write(a, reverse=True, remover=True),
        "fadeout": lambda a, b: m.FadeOut(a, shift=m.UP),
        "focus_on": lambda a, b: m.FocusOn(a),
        "circumscribe": lambda a, b: m.Circumscribe(a),
        "succession": lambda a, b: m.Succession(a.animate.shift(m.UP), m.FadeIn(b)),
        "swap": lambda a, b: m.Swap(a, b),
        "cyclic": lambda a, b: m.CyclicReplace(a, b),
        "group_animate": lambda a, b: m.VGroup(a, b).animate.arrange(m.DOWN),
    }

    def run(make, fast):
        out: dict = {}

        class S(Scene):
            def construct(self):
                a = m.Square().shift(m.LEFT * 2)
                b = m.Circle().shift(m.RIGHT * 2)
                self.add(a)
                self.play(make(a, b), run_time=0.2)
                out["r"] = [
                    (type(x).__name__, np.round(x.get_center(), 2).tolist())
                    for x in self.mobjects
                ]

        cfg = {"dry_run": True, "write_to_movie": False, "disable_caching": True,
               "verbosity": "ERROR", "progress_bar": "none", "preview": False}
        with tempconfig(cfg):
            if fast:
                with stage_fast_play_patches():
                    S().render()
            else:
                S().render()
        return out["r"]

    for name, factory in cases.items():
        assert run(factory, True) == run(factory, False), name


def test_fast_updaters_receive_play_duration():
    try:
        from manim import LEFT, RIGHT, Scene, Square, tempconfig
    except ImportError:
        return

    out: dict = {}

    class S(Scene):
        def construct(self):
            sq = Square().shift(LEFT * 2)
            sq.add_updater(lambda mob, dt: mob.shift(dt * RIGHT))
            self.add(sq)
            self.wait(1)
            out["x"] = float(sq.get_center()[0])

    cfg = {"dry_run": True, "write_to_movie": False, "disable_caching": True,
           "verbosity": "ERROR", "progress_bar": "none", "preview": False}
    with tempconfig(cfg):
        with stage_fast_play_patches():
            S().render()
    assert abs(out["x"] - (-1.0)) < 0.05


def test_discover_focus_binds_bare_focus_to_next_section():
    assert discover_focus_sections(FOCUS_SAMPLE, "Demo") == frozenset({"Gamma"})


def test_section_name_at_line_tracks_next_section():
    lines = FOCUS_SAMPLE.splitlines()
    gamma_line = next(i for i, ln in enumerate(lines, 1) if 'MathTex(r"g")' in ln)
    assert section_name_at_line(FOCUS_SAMPLE, "Demo", gamma_line) == "Gamma"
    alpha_line = next(i for i, ln in enumerate(lines, 1) if 'MathTex(r"a")' in ln)
    assert section_name_at_line(FOCUS_SAMPLE, "Demo", alpha_line) == "Alpha"


def test_resolve_stage_elide_only_when_focused():
    lines = FOCUS_SAMPLE.splitlines()
    gamma_line = next(i for i, ln in enumerate(lines, 1) if 'MathTex(r"g")' in ln)
    assert (
        resolve_stage_elide_section(FOCUS_SAMPLE, "Demo", gamma_line) == "Gamma"
    )
    alpha_line = next(i for i, ln in enumerate(lines, 1) if 'MathTex(r"a")' in ln)
    # Unfocused section while focus() is active → no elision.
    assert resolve_stage_elide_section(FOCUS_SAMPLE, "Demo", alpha_line) is None


def test_resolve_stage_elide_without_focus_keeps_full_prefix():
    src = '''
from manim import *
class Demo(Scene):
    def construct(self):
        self.next_section("Alpha")
        self.play(FadeIn(Text("a")))
        self.next_section("Beta")
        self.play(FadeIn(Text("b")))
'''
    lines = src.splitlines()
    beta = next(i for i, ln in enumerate(lines, 1) if 'Text("b")' in ln)
    # No focus() → never body-elide (correctness over Stage speed).
    assert resolve_stage_elide_section(src, "Demo", beta) is None


def test_strip_other_scene_classes():
    src = '''
from manim import *
class SceneA(Scene):
    def construct(self):
        self.wait()
class SceneB(Scene):
    def construct(self):
        self.wait()
'''
    out = strip_other_scene_classes(src, "SceneB")
    assert "SceneA" not in out
    assert "SceneB" in out


def test_elide_keeps_preamble_defs_and_focused_body():
    out = elide_unfocused_section_bodies(FOCUS_SAMPLE, "Demo", "Gamma")
    # Prior section plays dropped; focused body + helper def kept.
    assert "FadeIn(a)" not in out
    assert "FadeIn(b)" not in out
    assert "FadeIn(g)" in out
    assert "def replace_panel" in out
    assert "active_panel = VGroup()" in out
    assert "Text('H')" in out or 'Text("H")' in out
    assert "Gamma" in out and "Alpha" in out


def test_inject_still_saves_and_early_exit_one_pass():
    src = '''
from manim import *
class Demo(Scene):
    def construct(self):
        self.next_section("A")
        self.play(FadeIn(Text("a")))
        self.wait(0.1)
        self.play(FadeIn(Text("b")))
'''
    lines = src.splitlines()
    play_ends = [
        i for i, ln in enumerate(lines, 1) if "self.play" in ln or "self.wait" in ln
    ]
    # end lines ≈ statement lines for single-line calls
    line_to_key = {ln: f"k{ln}" for ln in play_ends}
    out = inject_still_saves_and_early_exit(
        src, "Demo", line_to_key, until_line=max(play_ends)
    )
    assert out.count("_manim_dock_still") == len(play_ends)
    assert "EndSceneEarlyException" in out
    # Saves must appear before the early exit.
    assert out.rfind("_manim_dock_still") < out.rfind("EndSceneEarlyException")


def test_strip_prior_section_animations_keeps_locals():
    src = '''
from manim import *
class Demo(Scene):
    def construct(self):
        self.next_section("Alpha")
        a = MathTex(r"a")
        self.play(FadeIn(a))
        self.wait(0.1)
        self.next_section("Beta")
        self.play(FadeIn(a))
'''
    out = strip_prior_section_animations(src, "Demo", "Beta")
    assert "MathTex" in out
    assert "FadeIn(a)" in out  # kept in Beta
    # Alpha play/wait stripped; assignment kept (ast.unparse may use single quotes).
    import re

    parts = re.split(r"next_section\(['\"]Beta['\"]\)", out, maxsplit=1)
    assert len(parts) == 2
    alpha, beta = parts
    assert "MathTex" in alpha
    assert "self.play" not in alpha
    assert "self.wait" not in alpha
    assert "self.play" in beta


def test_snapshot_fallback_aliases_primary_cache_key(tmp_path: Path):
    """When body elision fails, the PNG must still land under the primary key."""
    src = '''
from manim import *
class Demo(Scene):
    def construct(self):
        self.next_section("Alpha")
        geom = MathTex(r"g")
        self.play(FadeIn(geom))
        self.focus()
        self.next_section("Beta")
        self.play(FadeIn(geom))
'''
    path = tmp_path / "demo.py"
    path.write_text(src)
    lines = src.splitlines()
    beta_line = next(i for i, ln in enumerate(lines, 1) if 'next_section("Beta")' in ln)
    # Cursor on Beta play line.
    play_line = next(i for i, ln in enumerate(lines, 1) if i > beta_line and "FadeIn(geom)" in ln)

    primary = snapshot_cache_key(
        src, "Demo", play_line, quality="l", file_path=path, stage_elide_section="Beta"
    )
    # focus() enables body elision; that drops Alpha's ``geom =`` → NameError;
    # anim-strip / full should succeed and alias onto the primary key.
    with patch("manim_dock.snapshot._capture_inprocess") as inproc:
        calls = {"n": 0}

        def fake_capture(**kwargs):
            calls["n"] += 1
            code = kwargs["transformed"]
            cached = kwargs["cached_png"]
            base = kwargs["base"]
            # Body-elide transform has stub / no geom assign before Beta.
            if "geom = MathTex" not in code.split("Beta", 1)[0]:
                base.ok = False
                base.error = "name 'geom' is not defined"
                return base
            cached.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            base.ok = True
            base.engine = "inprocess"
            base.png_path = str(cached.resolve())
            return base

        inproc.side_effect = fake_capture
        result = snapshot_at_line(
            path,
            "Demo",
            play_line,
            source=src,
            quality="l",
            cache_dir=tmp_path,
            prefer_inprocess=True,
        )
    assert result.ok
    assert (tmp_path / f"{primary}.png").is_file()
    assert result.cache_key == primary
    assert calls["n"] >= 2  # body fail + anim-strip (or full)
