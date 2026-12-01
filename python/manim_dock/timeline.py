"""Transient Timeline view model: play / wait / add / section beats.

Uses stdlib ``ast`` only. Durations are read from literals (and simple module
constants); ``self.add`` gets a tiny virtual duration for Stage scrub spacing
only (not editable). The timeline is a view, never project truth.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from manim_dock.outline import SourceRange, _call_name, _line_range

DEFAULT_PLAY_RUNTIME = 1.0


# Virtual duration so static ``self.add`` beats spread on the scrub strip.
# Not Manim wall-clock time; not duration-editable.
ADD_BEAT_DURATION = 0.05


@dataclass
class TimelineEvent:
    id: str
    kind: str  # play | wait | add | next_section
    label: str
    method: str
    range: SourceRange
    start: float
    duration: float
    editable: bool
    duration_source: str  # literal | constant | default | unknown
    note: str = ""
    section: str = ""  # enclosing next_section label; "" before first section
    targets: list[str] = field(default_factory=list)
    #: End line of the ``construct`` statement that (transitively) runs this
    #: beat. Equals ``range.end_line`` for beats written directly in construct;
    #: for beats inside a ``self.helper()`` method it is the helper *call* line.
    call_line: int = 0
    #: Source span of the method that contains this beat (helper-aware lookup).
    method_start: int = 0
    method_end: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "method": self.method,
            "range": self.range.to_dict(),
            "start": self.start,
            "duration": self.duration,
            "editable": self.editable,
            "duration_source": self.duration_source,
            "note": self.note,
            "section": self.section,
            "targets": list(self.targets),
            "call_line": self.call_line,
            "method_start": self.method_start,
            "method_end": self.method_end,
        }


@dataclass
class SceneTimeline:
    path: str
    scene: str
    total_duration: float = 0.0
    events: list[TimelineEvent] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "scene": self.scene,
            "total_duration": self.total_duration,
            "events": [e.to_dict() for e in self.events],
            "errors": list(self.errors),
        }


def _literal_float(node: ast.AST | None) -> float | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _literal_float(node.operand)
        return None if inner is None else -inner
    return None


def _module_constants(tree: ast.AST) -> dict[str, float]:
    consts: dict[str, float] = {}
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                value = _literal_float(node.value)
                if value is not None:
                    consts[target.id] = value
    return consts


def _resolve_duration(
    node: ast.AST | None, constants: dict[str, float]
) -> tuple[float | None, str, bool, str]:
    """Return (duration, source, editable, note)."""
    lit = _literal_float(node)
    if lit is not None:
        return lit, "literal", True, ""
    if isinstance(node, ast.Name) and node.id in constants:
        return (
            constants[node.id],
            "constant",
            False,
            f"bound to {node.id} — edit the constant or replace with a literal in code",
        )
    if node is None:
        return None, "unknown", False, "no duration argument"
    try:
        code = ast.unparse(node)
    except Exception:
        code = "…"
    return None, "unknown", False, f"unsupported duration expression: {code}"


def _play_runtime(
    node: ast.Call, constants: dict[str, float]
) -> tuple[float, str, bool, str]:
    for kw in node.keywords:
        if kw.arg == "run_time":
            dur, source, editable, note = _resolve_duration(kw.value, constants)
            if dur is not None:
                return dur, source, editable, note
            return DEFAULT_PLAY_RUNTIME, "unknown", False, note
    return (
        DEFAULT_PLAY_RUNTIME,
        "default",
        True,
        "implicit Manim default run_time=1 — editing will insert run_time=",
    )


def _wait_duration(
    node: ast.Call, constants: dict[str, float]
) -> tuple[float, str, bool, str]:
    if not node.args:
        return 1.0, "default", True, "implicit wait(1) — editing will insert an argument"
    dur, source, editable, note = _resolve_duration(node.args[0], constants)
    if dur is not None:
        return dur, source, editable, note
    return 0.0, "unknown", False, note


def _section_label(node: ast.Call) -> str:
    if node.args:
        try:
            return ast.unparse(node.args[0]).strip("\"'")
        except Exception:
            pass
    for kw in node.keywords:
        if kw.arg == "name" and kw.value is not None:
            try:
                return ast.unparse(kw.value).strip("\"'")
            except Exception:
                pass
    return "section"


def _expr_binding_name(node: ast.AST) -> str | None:
    """Best-effort binding name from Name / Attribute / simple Subscript."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts: list[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            if cur.id == "self" and parts:
                return parts[0] if len(parts) == 1 else ".".join(reversed(parts))
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return ".".join(reversed(parts)) if parts else None
    if isinstance(node, ast.Subscript):
        base = _expr_binding_name(node.value)
        if base is None:
            return None
        try:
            sl = ast.unparse(node.slice)
        except Exception:
            sl = "…"
        return f"{base}[{sl}]"
    return None


def _ctor_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _starred_or_gen_targets(node: ast.AST) -> list[str]:
    """Best-effort targets from ``*[FadeIn(x) for x in hyp]`` / ``*hyp``."""
    if isinstance(node, ast.Starred):
        return _starred_or_gen_targets(node.value)
    if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
        names: list[str] = []
        for gen in node.generators:
            n = _expr_binding_name(gen.iter)
            if n:
                names.append(n)
        return names
    n = _expr_binding_name(node)
    return [n] if n else []


def _anim_ctor_and_targets(arg: ast.AST) -> tuple[str | None, list[str]]:
    """From ``Write(title)`` → ``('Write', ['title'])``; bare Name → ``(None, ['title'])``."""
    if isinstance(arg, ast.Starred):
        return None, _starred_or_gen_targets(arg)
    if not isinstance(arg, ast.Call):
        name = _expr_binding_name(arg)
        return None, [name] if name else []
    ctor = _ctor_name(arg)
    targets: list[str] = []
    for a in arg.args:
        if isinstance(a, ast.Starred):
            targets.extend(_starred_or_gen_targets(a))
            continue
        n = _expr_binding_name(a)
        if n:
            targets.append(n)
    return ctor, targets


def _unique_preserve(names: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _play_targets_and_label(call: ast.Call) -> tuple[list[str], str]:
    """Extract animated target bindings and a human label for ``self.play(...)``."""
    fragments: list[str] = []
    all_targets: list[str] = []
    for arg in call.args:
        ctor, targets = _anim_ctor_and_targets(arg)
        all_targets.extend(targets)
        if ctor and targets:
            if len(targets) == 1:
                fragments.append(f"{ctor}({targets[0]})")
            else:
                fragments.append(f"{ctor}({', '.join(targets)})")
        elif ctor:
            fragments.append(f"{ctor}…")
        elif targets:
            fragments.append(", ".join(targets))

    targets = _unique_preserve(all_targets)
    if len(fragments) == 1:
        ctor, frag_targets = _anim_ctor_and_targets(call.args[0])
        if ctor and frag_targets:
            label = f"{ctor} {' '.join(frag_targets)}"
        elif ctor:
            label = f"play({ctor}…)"
        else:
            label = fragments[0]
    elif fragments:
        label = "play " + ", ".join(fragments)
    else:
        label = "play(...)"
    return targets, label


def play_call_label(call: ast.Call) -> tuple[list[str], str]:
    """Public helper for Outline (and Timeline) play-event labels + targets."""
    return _play_targets_and_label(call)


def _add_targets_and_label(call: ast.Call) -> tuple[list[str], str]:
    """Bindings and label for ``self.add(...)`` (static layout beats)."""
    targets: list[str] = []
    for arg in call.args:
        n = _expr_binding_name(arg)
        if n:
            targets.append(n)
    targets = _unique_preserve(targets)
    if targets:
        label = f"add({', '.join(targets)})"
    elif call.args:
        try:
            label = f"add({ast.unparse(call.args[0])})"
        except Exception:
            label = "add(...)"
    else:
        label = "add(...)"
    return targets, label


def add_call_label(call: ast.Call) -> tuple[list[str], str]:
    """Public helper for Outline (and Timeline) add-event labels + targets."""
    return _add_targets_and_label(call)


def _methods_by_name(
    class_def: ast.ClassDef,
    classes: dict[str, ast.ClassDef] | None = None,
    _seen: set[str] | None = None,
) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Methods of ``class_def`` plus those inherited from in-file base classes.

    Subclass definitions override base ones (so ``self.helper()`` resolves like
    Python's MRO for the common single-inheritance case).
    """
    out: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    seen = _seen if _seen is not None else set()
    seen.add(class_def.name)
    if classes:
        for base in class_def.bases:
            if (
                isinstance(base, ast.Name)
                and base.id in classes
                and base.id not in seen
            ):
                out.update(_methods_by_name(classes[base.id], classes, seen))
    for node in class_def.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node
    return out


def _collect_calls_in_order(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[ast.Call]:
    """Collect play/wait/add/next_section (and helper) calls in statement order.

    Does **not** descend into nested ``def`` / ``class`` bodies — those plays are
    not construct-sequence beats (Stage/Timeline). Class-level ``self.helper()``
    expansion still happens via ``_expand_method``.
    """
    calls: list[ast.Call] = []

    class Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            return

        def visit_Call(self, node: ast.Call) -> None:
            if _call_name(node) is not None:
                calls.append(node)
            # Still visit args (e.g. unlikely) but typically play/wait are statements.
            self.generic_visit(node)

    for stmt in fn.body:
        Visitor().visit(stmt)
    return calls


def _expand_method(
    method_name: str,
    methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    constants: dict[str, float],
    events: list[TimelineEvent],
    t: float,
    counter: list[int],
    stack: set[str],
    current_section: list[str],
    root_line: int | None = None,
) -> float:
    if method_name in stack:
        return t
    fn = methods.get(method_name)
    if fn is None:
        return t
    stack.add(method_name)
    m_start = int(getattr(fn, "lineno", 0) or 0)
    m_end = int(getattr(fn, "end_lineno", None) or m_start)
    try:
        for call in _collect_calls_in_order(fn):
            name = _call_name(call)
            if name is None:
                continue
            if name in {"play", "wait", "add", "next_section"}:
                counter[0] += 1
                eid = f"e{counter[0]}"
                rng = _line_range(call)
                call_line = root_line if root_line is not None else (
                    rng.end_line or rng.start_line
                )
                if name == "next_section":
                    label = _section_label(call)
                    current_section[0] = label
                    events.append(
                        TimelineEvent(
                            id=eid,
                            kind="next_section",
                            label=label,
                            method=method_name,
                            range=rng,
                            start=t,
                            duration=0.0,
                            editable=False,
                            duration_source="n/a",
                            note="section marker",
                            section=label,
                            call_line=call_line,
                            method_start=m_start,
                            method_end=m_end,
                        )
                    )
                elif name == "wait":
                    dur, source, editable, note = _wait_duration(call, constants)
                    try:
                        arg = ast.unparse(call.args[0]) if call.args else ""
                        label = f"wait({arg})" if arg else "wait()"
                    except Exception:
                        label = "wait(...)"
                    events.append(
                        TimelineEvent(
                            id=eid,
                            kind="wait",
                            label=label,
                            method=method_name,
                            range=rng,
                            start=t,
                            duration=dur,
                            editable=editable,
                            duration_source=source,
                            note=note,
                            section=current_section[0],
                            call_line=call_line,
                            method_start=m_start,
                            method_end=m_end,
                        )
                    )
                    t += dur
                elif name == "add":
                    targets, label = _add_targets_and_label(call)
                    events.append(
                        TimelineEvent(
                            id=eid,
                            kind="add",
                            label=label,
                            method=method_name,
                            range=rng,
                            start=t,
                            duration=ADD_BEAT_DURATION,
                            editable=False,
                            duration_source="n/a",
                            note="static add — Stage scrub only; not timed",
                            section=current_section[0],
                            targets=targets,
                            call_line=call_line,
                            method_start=m_start,
                            method_end=m_end,
                        )
                    )
                    t += ADD_BEAT_DURATION
                else:  # play
                    dur, source, editable, note = _play_runtime(call, constants)
                    targets, label = _play_targets_and_label(call)
                    events.append(
                        TimelineEvent(
                            id=eid,
                            kind="play",
                            label=label,
                            method=method_name,
                            range=rng,
                            start=t,
                            duration=dur,
                            editable=editable,
                            duration_source=source,
                            note=note,
                            section=current_section[0],
                            targets=targets,
                            call_line=call_line,
                            method_start=m_start,
                            method_end=m_end,
                        )
                    )
                    t += dur
            elif name in methods and name not in stack:
                # Helper beat: self.title_card()
                t = _expand_method(
                    name,
                    methods,
                    constants,
                    events,
                    t,
                    counter,
                    stack,
                    current_section,
                    root_line=root_line
                    if root_line is not None
                    else (_line_range(call).end_line or _line_range(call).start_line),
                )
    finally:
        stack.discard(method_name)
    return t


def parse_scene_timeline(source: str, path: str, scene_name: str) -> SceneTimeline:
    result = SceneTimeline(path=path, scene=scene_name)
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        result.errors.append(f"SyntaxError: {exc.msg} (line {exc.lineno})")
        return result

    scene_cls: ast.ClassDef | None = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == scene_name:
            scene_cls = node
            break
    if scene_cls is None:
        result.errors.append(f"Scene class not found: {scene_name}")
        return result

    constants = _module_constants(tree)
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    methods = _methods_by_name(scene_cls, classes)
    if "construct" not in methods:
        result.errors.append("Scene has no construct() method")
        return result

    events: list[TimelineEvent] = []
    total = _expand_method(
        "construct", methods, constants, events, 0.0, [0], set(), [""]
    )
    result.events = events
    result.total_duration = total
    return result


def parse_file_timeline(path: str | Path, scene_name: str) -> SceneTimeline:
    file_path = Path(path)
    source = file_path.read_text(encoding="utf-8")
    return parse_scene_timeline(source, path=str(file_path), scene_name=scene_name)
