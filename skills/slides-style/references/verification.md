# How motion Was Checked Against manim

The engine is a port, so "correct" means "does what manimgl does". Three
layers of tests check that against manim itself (3b1b/manim `fafa083`, run
headless), not against our reading of its code.

## 1. Exact numbers (tests/js, `npm test`)

`tests/reference/gen_fixtures.py` runs manimlib and records its outputs in
`tests/fixtures/manim_reference.json`; the Node tests assert the port
reproduces them, to a relative 2e-6 (manim works in float32) unless noted.

| Fixture group | What manim computed |
|---|---|
| `rate_functions` | every rate function on a grid of t |
| `sub_alphas`, `group_timings`, `integer_interpolate` | lagged sub-alphas, AnimationGroup and LaggedStart start/end times |
| `write_defaults`, `write_schedule` | Write's run time and lag for n glyphs, and each glyph's fill opacity and stroke width through a real `Write` |
| `shapes` | the points of every shape class |
| `insert_curves`, `alignments`, `family_alignment`, `partials` | curve insertion (including numpy's tie-breaking), path alignment, family alignment, partial paths |
| `arcs`, `cubic_approximations`, `svg_paths` | arc paths, cubic-to-quadratic approximation, SVG path parsing |
| `matching_blocks` | the longest-common-run matching TransformMatchingTex uses |
| `flashes`, `interpolation` | ShowPassingFlash bounds, VShowPassingFlash width profiles, Indicate's target |
| `coordinates` | smoothing handles, FunctionGraph points, NumberLine and Axes geometry, `c2p`, graphs on axes |

`tests/fixtures/manim_tex.json` holds glyph boxes of manim's `Tex` (basic
template) for five formulas; `tex.test.mjs` requires the same glyph count
and order, a `0` exactly `font_size / 144` tall, and every glyph within
0.06 units (8 px at 1080p) of manim's. The residue is MathJax's spacing
and script-size fonts against TeX's, which no web engine removes short of
running TeX.

## 2. Pixels (tests/reference, run by hand)

`gen_frames.py` renders 14 cases with manim (static scenes, and animations
frozen mid-way: Transform, arc Transform, ShowCreation, FadeIn with shift,
Indicate, Write early and late, LaggedStartMap, FlashAround, a camera zoom,
TeX static and mid-Write); `frames.mjs` builds the same cases with motion;
`compare_frames.py` rasterises ours in Chromium and diffs. Result on
2026-12-09, mean absolute difference (0-255) and share of pixels off by
more than 64:

| Case | mean | far px |
|---|---|---|
| shapes, highlights, zoom, all non-TeX animations | 0.004-0.15 | 0-0.03 % |
| `tex_write` | 0.40 | 0.20 % |
| `tex_static` | 1.18 | 0.54 % |

Outside TeX the only difference is antialiasing (manim's edge ramp is about
a third of a pixel wider). TeX differs by the glyph offsets above.

To rerun (needs manimgl and its dependencies in a Python environment, and
Playwright's Chromium):

```bash
python tests/reference/gen_frames.py /tmp/cmp/manim
node tests/reference/frames.mjs /tmp/cmp/ours
uv run --with playwright --with numpy --with pillow tests/reference/compare_frames.py /tmp/cmp/manim /tmp/cmp/ours /tmp/cmp/diff
```

## 3. Decks (scripts/render_deck.py)

The template decks, both themes, render every step in headless Chromium
with no console errors and no layout findings, and every step plays back
at 50-60 frames a second (`--playback`). `player.test.mjs` checks that
rebuilding any step instantly gives exactly the state that playing through
it in real time gives, which is what makes back, jump and reload safe.

## Not used as a reference

[manim-web](https://github.com/maloyan/manim-web) ports ManimCE (not
manimgl), with a sigmoid `smooth` and WebGL rendering; its numbers differ
from 3b1b's by design. Its idea of an image-similarity harness against
real manim renders is what layer 2 does.
