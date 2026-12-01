# Changelog

Versioning follows **git tags** (`v0.2.12`, …) and [GitHub Releases](https://github.com/koseishinoda/manim-dock/releases).

## 0.2.19

Stage/Timeline with helper methods defined **outside `construct`** (`self.helper()` in the scene class or an in-file base class):

- Fix Stage stopping/blanking on helper beats: still-saves and early-exit now work **inside helper methods**, not only `construct` (cursor/scrub on a helper line used to inject the exit at the top of `construct` → empty still)
- Beats are handled in **execution order**, not source-line order (a helper defined below `construct` used to break the ladder `until` line, the cursor→beat lookup and section detection)
- A helper called several times no longer shares one still: beats get an **occurrence** (n-th run of that line) in the cache key; the ladder saves under the n-th key; Stage passes the exact timeline event so scrubbing a repeated helper line shows the right call
- Helper beats are keyed by the `construct` call statement (everything executed before it), so edits after the call do not invalidate earlier stills
- Timeline expands helpers inherited from in-file base classes; events carry `call_line` and method span (used by Python and the extension's cursor→beat mapping)
- Snapshot cache version `v11-helper-beats`

## 0.2.18

Hardening pass (bugs, correctness, performance):

- **Stage end-state fast path:** `Uncreate`, `Unwrite`, `Create/Write(remover=True)` and `FocusOn` now remove their mobject (were left on screen); `Succession`/`Circumscribe` no longer crash (`_setup_scene` before `begin`); `CyclicReplace`/`Swap` and other group transforms fall back to Manim's real lifecycle; `dt`-driven updaters now advance by the play's duration
- **Shared still cache no longer wiped:** completing one scene's index used to delete every other scene's/file's stills (the cache dir is global). Replaced by LRU pruning (768 MB / 30 days, rate-limited, stray temp sweep)
- **Stale stills after helper edits:** memoized beat keys now include the local-import fingerprint (editing `shared.py` with an unchanged scene file reused old PNGs); helper-module discovery is memoized and `stat`-revalidated (fewer parses per cursor move)
- **Cache keys:** prefix digest now covers helper classes, the scene class's bases/decorators
- **Sibling-scene strip** keeps in-file base classes of the Stage scene (was `NameError` for `class Base(Scene)` / `class SceneN(Base)`)
- Atomic PNG writes (no half-written stills observed), no leftover `.inproc_*` scratch dirs, no stale PNG pickup between captures
- Warm worker: module-level `print` in user code can no longer corrupt the RPC stream; `sys.exit()` in a scene no longer kills the worker; an error reply no longer carries a previous request's id
- Extension host: UTF-8 characters split across stdout chunks no longer break worker/one-shot JSON (non-ASCII paths/labels); EPIPE on worker stdin cannot crash the host
- Section ladder: beats ending on the same line share one capture instead of triggering all fallback renders
- Snapshot cache version `v10-hardening` (stale stills re-captured)

## 0.2.17

- Stage snapshot: fix **`TransformFromCopy`** fast path (was `become()`-ing the new mobject into the source copy, so parts of equations such as `L(s)` vanished from the Stage still); now uses Manim's real begin/finish/clean-up
- Snapshot cache version bumped (`v9-transform-from-copy`) so stale stills are re-captured

## 0.2.16

- Stage snapshot: **`FadeTransform`** (and other `Transform`/group animations that override `begin`/`clean_up_from_scene`, e.g. `TransformMatching*`) now use Manim's real begin/finish/clean-up in the fast path — fixes `get_point_mobject not implemented for Mobject`
- Snapshot cache fingerprint and warm-worker eviction now follow transitive same-directory imports (`v8-local-imports`)
- **Render Concatenated Video:** write unique `final_YYYYMMDD_HHMMSS.mp4` beside the script (no longer overwrite a single `final.mp4`)

## 0.2.15

- Outline: scene-row ▶ renders the **full scene** again (section ▶ stays on `next_section` rows)

## 0.2.14

- **Stage fundamental path:** interactive stills are **index lookup first**; on miss, fill the whole current section in **one construct ladder** (O(prefix) once), then scrub hits are ~1ms — not O(prefix) per cursor move
- Stage: body-elision → anim-strip → full fallback; alias PNG to index key; do not CLI-retry in-process failures
- Fix Stage body-elision without ``focus()``: was dropping prior sections and caching preamble-only stills at late ``next_section`` lines (ArgumentSemicircle Section D empty Stage)
- Fix Stage ladder stills: redraw camera before ``get_image()`` after play fast-forward (was caching solid-gray empty PNGs)
- Fix Stage/Timeline sync for multi-line plays; keep warm worker on scrub; memoized beat index; section-scoped render transforms
- Outline/Timeline/Stage: ignore `self.play` / `wait` inside **nested `def` helpers** (not construct-sequence beats; class-level `self.helper()` still expands)
- Render Section (QL): do **not** share the Stage warm worker (ladder was blocking ▶ QL)

## 0.2.13

- Outline: inline **▶** on each `next_section` row → Render This Section (QL)
- Timeline: section render control labeled **▶ QL** (more visible)

## 0.2.12

Stage speed (Nyquist long multi-class scenes):

- Fix still-index **rebuilding every beat key with a full AST parse** (~6s per Stage move on ArgumentSemicircle) → batch prefix (~0.2s)
- Fix **cache key mismatch** with section elision (was re-capturing on every cursor move)
- Share project `media/Tex` / `media/texts`; play end-state fast-forward; section body elision + strip sibling `Scene*` classes
- Focused last Semicircle section: miss ~1–6s, **cache hit ~0.3s** (was ~7s+ even on “hit”)

## 0.2.11

Stage speed + section-scoped render:

- **Stage still index:** prefix-digest PNG cache, warm `manim_dock serve` worker, in-process last-frame capture, background beat ladder (`manimDock.stage.refresh`)
- **Render Section (QL)** as primary play (current `next_section`); **Render Full Scene** explicit; Timeline section **▶** button
- Section-only transform skips prior chapters and **early-exits** before the next section
- Warm-worker render; still-index pauses/aborts on scrub; orphan still prune when index completes
- Design note: [docs/stage-still-index.md](docs/stage-still-index.md)

## 0.2.10

- Timeline / Stage / Outline treat `self.add(...)` as static beats (scrub spacing only; not duration-editable or reorderable)

## 0.2.9

- Outline scene checkboxes + **Render Concatenated Video**: re-render checked scenes (file order) at chosen quality, write `concat.txt` + `final.mp4` (requires `ffmpeg` on PATH)

## 0.2.8

- Stage still captures **after** the statement under the cursor (incl. multi-line `self.play` / `MathTex`), not the previous command

## 0.2.7

- Fix Stage/Timeline `spawn E2BIG` on large scene buffers: pass source via stdin (not argv) and drop oversized env vars from the sidecar child

## 0.2.6

- Fix Stage snapshot injecting `raise EndSceneEarlyException()` at module scope when the cursor is on the last line of a scene class (or on class-body attributes) — raise only inside `construct()`

## 0.2.5

- Fix render preview picking the wrong media: parse rich-wrapped `File ready at` paths, accept stills (PNG), never fall back to an unrelated scene's mp4

## 0.2.4

- Fix `manimDock.pythonPath` precedence: workspace / project `.venv` before user-level path (stops leftover global paths from other repos winning)
- Marketplace icon (`media/icon.png`)

## 0.2.3

- README Stage & Timeline screenshot (Nyquist shift still)

## 0.2.2

Public disclosure hygiene:

- Versioning by git tags only; drop V1/V2/V3 roadmap docs
- Untrack `.cursor/` (agents/rules/skills stay local)
- Remove personal validation checklist, assessment write-ups, cut-list, Nyquist plan/concat
- Trim README / contributor docs; keep Nyquist as a plain multi-scene example

## 0.2.1

Disclosure trim + Stage reliability:

- Drop obsolete Stage/layout/Doctor/Insert APIs (no dormant surfaces)
- Unified Stage & Timeline only; Manim stills; URI delivery; Konva removed
- Fix re-open Stage while panel already open (Outline section switch)
- Fix Render-from-Section to use bare `next_section` names

## 0.2.0

Stage stills, Timeline assist, Sideview handoff:

- **Stage:** Manim still at scrub (`snapshot_at_line`); plain `<img>`; keep last frame while capturing
- **Timeline:** duration / reorder patches; unified Stage & Timeline panel (`manimDock.openStageTimeline`)
- **Open in Sideview** handoff
- **Cuts (no dormant APIs):** Stage drag/align/Properties, Insert Wait/Play, Doctor, AST layout/scrub, Konva

## 0.0.2

- `manimDock.patchMode`; VSIX packaging; library browser; render-method; Timeline pacing depth

## 0.0.1

- Foundation: Outline, Stage, Timeline, extract, templates, section-aware render
