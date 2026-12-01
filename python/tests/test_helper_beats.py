"""Beats inside ``self.helper()`` methods defined outside ``construct``."""

from __future__ import annotations

from manim_dock.snapshot import (
    inject_early_exit,
    inject_still_saves_and_early_exit,
    snapshot_cache_key,
)
from manim_dock.still_index import beat_for_line, build_index_beats, clear_beats_cache
from manim_dock.timeline import parse_scene_timeline

SRC = '''\
from manim import *


class Base(Scene):
    def base_helper(self):
        self.play(Write(Text("b")))


class S(Base):
    def construct(self):
        self.next_section("One")
        self.play(Write(Text("a")))
        self.step(1)
        self.step(2)
        self.base_helper()
        self.play(FadeOut(Text("z")))

    def step(self, n):
        x = Dot()
        self.play(FadeIn(x))
        self.wait(0.1)
'''


def _line(needle: str, nth: int = 0) -> int:
    hits = [i for i, ln in enumerate(SRC.splitlines(), 1) if needle in ln]
    return hits[nth]


def test_timeline_helper_events_carry_call_line_and_method_span():
    tl = parse_scene_timeline(SRC, "s.py", "S")
    helper = [e for e in tl.events if e.method == "step"]
    assert len(helper) == 4  # two calls x (play + wait)
    assert {e.call_line for e in helper} == {_line("self.step(1)"), _line("self.step(2)")}
    assert all(e.method_start <= e.range.end_line <= e.method_end for e in helper)
    # in-file base-class helper is expanded too
    assert any(e.method == "base_helper" for e in tl.events)
    top = [e for e in tl.events if e.method == "construct"]
    assert all(e.call_line == e.range.end_line for e in top)


def test_repeated_helper_lines_get_distinct_keys_and_occurrences():
    clear_beats_cache()
    beats = build_index_beats("s.py", "S", source=SRC)
    play_line = _line("FadeIn(x)")
    same = [b for b in beats if b.source_line == play_line]
    assert [b.occurrence for b in same] == [0, 1]
    assert len({b.cache_key for b in beats}) == len(beats)
    # keys follow execution order, ordinals are execution order
    assert [b.ordinal for b in beats] == list(range(len(beats)))


def test_beat_for_line_is_helper_aware():
    clear_beats_cache()
    beats = build_index_beats("s.py", "S", source=SRC)
    # On a helper beat → first occurrence
    b = beat_for_line(beats, _line("FadeIn(x)"))
    assert b is not None and b.occurrence == 0 and b.method == "step"
    # Call line in construct → LAST beat of that helper call (state after it)
    call1 = beat_for_line(beats, _line("self.step(1)"))
    assert call1 is not None and call1.method == "step"
    assert call1.call_line == _line("self.step(1)")
    assert call1.source_line == _line("self.wait(0.1)")
    # Line after helper call 2 but before base_helper → still helper 2's last beat
    after2 = beat_for_line(beats, _line("self.step(2)") + 0)
    assert after2 is not None and after2.call_line == _line("self.step(2)")
    # A non-beat line inside the helper (x = Dot()) → beat before the helper ran
    pre = beat_for_line(beats, _line("x = Dot()"))
    assert pre is not None and pre.method == "construct"
    # construct line below a helper defined further down the file
    last = beat_for_line(beats, _line("FadeOut(Text"))
    assert last is not None and last.source_line == _line("FadeOut(Text")


def test_key_uses_call_site_prefix_not_later_edits():
    clear_beats_cache()
    k1 = [b.cache_key for b in build_index_beats("s.py", "S", source=SRC)]
    edited = SRC.replace('Text("z")', 'Text("changed")')
    k2 = [b.cache_key for b in build_index_beats("s.py", "S", source=edited)]
    # Edit AFTER the helper calls leaves earlier beat keys untouched.
    assert k1[:-1] == k2[:-1] and k1[-1] != k2[-1]
    # Editing the helper body busts every beat (helper is in the key header).
    k3 = [
        b.cache_key
        for b in build_index_beats("s.py", "S", source=SRC.replace("Dot()", "Dot(color=RED)"))
    ]
    assert k3[0] != k1[0]


class _Stop(Exception):
    pass


def _run(code: str):
    """Exec injected source with a stub Scene; return the recorder."""
    import sys
    import types

    mod = types.ModuleType("manim")
    mod.__dict__.update(
        {n: (lambda *a, **k: None) for n in ("Write", "Text", "FadeIn", "FadeOut", "Dot")}
    )
    mod.Scene = type("Scene", (), {})
    exc = types.ModuleType("manim.utils.exceptions")
    exc.EndSceneEarlyException = _Stop
    utils = types.ModuleType("manim.utils")
    saved = {k: sys.modules.get(k) for k in ("manim", "manim.utils", "manim.utils.exceptions")}
    sys.modules.update(
        {"manim": mod, "manim.utils": utils, "manim.utils.exceptions": exc}
    )
    try:
        ns: dict = {}
        exec(compile(code.replace("from manim import *", "from manim import Scene, Write, Text, FadeIn, FadeOut, Dot"), "x", "exec"), ns)
        log: list = []
        scene = ns["S"]()
        scene.play = lambda *a, **k: log.append("play")
        scene.wait = lambda *a, **k: log.append("wait")
        scene.next_section = lambda *a, **k: None
        from manim_dock.snapshot import resolve_ladder_key

        def save(key):
            resolved = resolve_ladder_key(scene, key)
            if resolved is not None:
                log.append(("save", resolved))

        scene._manim_dock_still = save
        try:
            scene.construct()
        except _Stop:
            log.append("STOP")
        return log
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def test_early_exit_inside_helper_honours_occurrence():
    line = _line("self.wait(0.1)")
    first = _run(inject_early_exit(SRC, line, scene_name="S", occurrence=0))
    second = _run(inject_early_exit(SRC, line, scene_name="S", occurrence=1))
    # a(1 play) + step1(play,wait) STOP vs + step2(play,wait) STOP
    assert first == ["play", "play", "wait", "STOP"]
    assert second == ["play", "play", "wait", "play", "wait", "STOP"]


def test_ladder_saves_in_helpers_and_nth_key_per_run():
    play_l = _line("FadeIn(x)")
    wait_l = _line("self.wait(0.1)")
    a_l = _line('Write(Text("a"))')
    code = inject_still_saves_and_early_exit(
        SRC,
        "S",
        {a_l: "ka", play_l: ("p0", "p1"), wait_l: ("w0", "w1")},
        _line("FadeOut(Text"),
    )
    log = _run(code)
    saves = [e[1] for e in log if isinstance(e, tuple)]
    assert saves == ["ka", "p0", "w0", "p1", "w1"]
    assert log[-1] == "STOP"


def test_snapshot_key_depends_on_occurrence():
    a = snapshot_cache_key(SRC, "S", 20, occurrence=0)
    b = snapshot_cache_key(SRC, "S", 20, occurrence=1)
    assert a != b
