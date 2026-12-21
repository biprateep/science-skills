# 3Blue1Brown Animation Standards, Learned from manim

What the animated pathway reproduces, and the evidence for it. Measured on
2026-12-09 from two sources:

| Source | Version | Licence | Used for |
|---|---|---|---|
| [3b1b/manim](https://github.com/3b1b/manim) (manimgl) | `fafa083`, 2026-09-09 | MIT | defaults, algorithms (easing curves, Write staggering), which may be ported with attribution |
| [3b1b/videos](https://github.com/3b1b/videos) | `31f8ffe`, 2026-11-10 | CC BY-NC-SA 4.0 | how the videos actually use manim: 110 files, 181,731 lines of scenes from 2022-2026; conventions and counts only, **no code copied** |

Counts below are occurrences in the 2022-2026 scenes (10,715 `self.play`
calls).

---

## 1. Canvas and units

- **16:9, frame height 8 units**, so the frame is 14.22 × 8 units. At
  1920 × 1080, **1 unit = 135 px**.
- **Spacing constants**: `SMALL_BUFF` 0.1 (14 px), `MED_SMALL_BUFF` 0.25
  (34 px), `MED_LARGE_BUFF` 0.5 (68 px), `LARGE_BUFF` 1.0 (135 px); objects
  sit 0.5 units (68 px) from a frame edge and 0.25 units (34 px) from each
  other by default. `arrange` and `next_to` use these (`MED_LARGE_BUFF` and
  `LARGE_BUFF` most).
- 30 fps; 3b1b renders at 4K and raises saturation ×1.5 at encoding, so
  the palette looks more vivid on screen than its hex values.

## 2. The look

- **Background `#000000`** in 3b1b's own config (manim's default is
  `#333333`).
- **Text in CMU Serif**, math in LaTeX's Computer Modern (`Tex` 2,719,
  `Text` 1,903, `TexText` 391). Everything is serif.
- **Default colours**: text and tex white; lines and axes `GREY_B`
  `#BBBBBB`; vector strokes `GREY_A` `#DDDDDD`; fills `GREY_C` `#888888`.
- **Thin strokes**: manim's default is 4, but scenes set 1 (277), 2 (201), 0
  (199), 3 (126); 5 and above for emphasis.

### Palette

Each hue has five shades, A (lightest) to E (darkest); the bare name is C.

| Hue | A | B | C | D | E |
|---|---|---|---|---|---|
| BLUE | `#C7E9F1` | `#9CDCEB` | `#58C4DD` | `#29ABCA` | `#1C758A` |
| TEAL | `#ACEAD7` | `#76DDC0` | `#5CD0B3` | `#55C1A7` | `#49A88F` |
| GREEN | `#C9E2AE` | `#A6CF8C` | `#83C167` | `#77B05D` | `#699C52` |
| YELLOW | `#FFF1B6` | `#FFEA94` | `#FFFF00` | `#F4D345` | `#E8C11C` |
| GOLD | `#F7C797` | `#F9B775` | `#F0AC5F` | `#E1A158` | `#C78D46` |
| RED | `#F7A1A3` | `#FF8080` | `#FC6255` | `#E65A4C` | `#CF5044` |
| MAROON | `#ECABC1` | `#EC92AB` | `#C55F73` | `#A24D61` | `#94424F` |
| PURPLE | `#CAA3E8` | `#B189C6` | `#9A72AC` | `#715582` | `#644172` |
| GREY | `#DDDDDD` | `#BBBBBB` | `#888888` | `#444444` | `#222222` |

Also `PINK #D147BD`, `ORANGE #FF862F`, and the colormap
`[BLUE_E, GREEN, YELLOW, RED]`.

**Usage** (named colours, all shades): YELLOW 1,482 · WHITE 1,151 · BLUE 958
· RED 805 · TEAL 660 · BLACK 611 · GREEN 398 · PINK 365 · greys ~700. Yellow
is the highlight colour; blue, red, teal and green tag variables; black
appears mostly as a back-stroke behind text (below).

### Type sizes

`font_size` 144 makes a digit one unit tall, so a digit is
`font_size × 135 / 144` px tall, and a CSS font size of about
`1.34 × font_size` px gives the same look. Most used: 36 (436), 72 (340),
60 (294), 24 (254), 30 (210), 48 (the default; 95), 90 (96).

| manim `font_size` | 24 | 36 | 48 | 60 | 72 | 90 |
|---|---|---|---|---|---|---|
| CSS px at 1080p | 32 | 48 | 64 | 80 | 96 | 120 |

## 3. Time

- **Default play: 1 s.** Most plays keep it; explicit `run_time` has a
  median of 2 s (2 s: 1,401; 3 s: 826; 1 s: 459; 5 s: 338; 4 s: 307).
- **Waits**: a bare `self.wait()` (1 s) 4,954 times; explicit waits median
  2 s. The rhythm is *play, then let it sit*.
- Defaults that are not 1 s: `Write` 1 s, or 2 s past 15 glyphs;
  `DrawBorderThenFill` 2 s; `TransformMatching*` 2 s; `LaggedStartMap` 2 s;
  `FocusOn` 2 s; homotopies and phase flows 3 s.

## 4. Easing (`rate_func`)

The default everywhere is **`smooth`**, a quintic with zero first and
second derivatives at both ends:

    smooth(t) = t³ (10 s² + 5 s t + t²),  s = 1 − t

which is `bezier([0, 0, 0, 1, 1, 1])`. Others, by use: `linear` (197:
continuous motion, rotations, `Write`), `there_and_back` (81: out and back,
`Indicate`), `there_and_back_with_pause` (33), `rush_into` / `rush_from`
(18 / 12), `wiggle` (18), `running_start` (6), `overshoot` (3).

| Name | Definition (manim, MIT) |
|---|---|
| `smooth` | above |
| `rush_into` | `2 smooth(t/2)` |
| `rush_from` | `2 smooth((t+1)/2) − 1` |
| `double_smooth` | `smooth` on each half |
| `there_and_back` | `smooth(2t)` up to ½, `smooth(2 − 2t)` after |
| `there_and_back_with_pause` | the same with a hold of ⅓ in the middle |
| `running_start` | `bezier([0, 0, −0.5, −0.5, 1, 1, 1])` |
| `overshoot` | `bezier([0, 0, 1.5, 1.5, 1, 1])` |
| `wiggle` | `there_and_back(t) · sin(2πt)` |
| `squish_rate_func(f, a, b)` | `f` compressed into the time window [a, b] |

## 5. Staggering (`lag_ratio`)

A group animation runs its parts with each starting `lag_ratio` of a part's
duration after the previous one, the whole fitted into `run_time`.

- Used: 0.1 (714), 0.5 (326), 0.2 (222), 0.25 (205), 0.01 (193, long
  lists), 0.05 (137, `LaggedStart`'s default), 1.0 (104, strictly one after
  another).
- **`Write`** staggers glyphs by `min(4 / (n + 1), 0.2)` for `n` glyphs,
  linear easing, and each glyph first traces its outline (stroke width 2,
  in the glyph's colour), then fills (`DrawBorderThenFill`: the outline is
  drawn in the first half, the fill blends in over the second).
- **`ShowCreation`** draws strokes along their length, one sub-path after
  another (`lag_ratio` 1).

## 6. The animation vocabulary, by use

| Rank | Animation | Uses | What it does |
|---|---|---|---|
| 1 | `FadeIn` / `FadeOut` | 3,161 / 2,783 | opacity, usually with a small `shift` (0.1-0.5 units: 14-68 px; up most) or `scale` (0.5, 2) |
| 2 | `.animate` | 5,504 | tween any property: position, colour, opacity, scale |
| 3 | `Write` | 1,541 | trace glyph outlines, then fill, staggered |
| 4 | `ShowCreation` | 1,156 | draw a stroke along its length |
| 5 | `TransformFromCopy` | 954 | a copy of a part flies into place in another expression |
| 6 | `LaggedStart(Map)` / `AnimationGroup` | 1,590 / 634 | stagger or group |
| 7 | `MoveToTarget`, `Restore` | 480 / 251 | move to a prepared state, and back |
| 8 | `FadeTransform` | 412 (+80 pieces) | cross-fade one shape into another while morphing position and size |
| 9 | `ReplacementTransform` / `Transform` | 409 / 345 | morph one shape into another, straight or along an arc (`path_arc` 45°, 30°, 90°) |
| 10 | `GrowArrow` / `GrowFromCenter` / `GrowFromPoint` / `GrowFromEdge` | 324 / 227 / 36 / 44 | grow from a point |
| 11 | `Rotate` | 206 | rotate |
| 12 | `TransformMatchingTex` / `Shapes` / `Strings` | 191 / 141 / 66 | rearrange an equation: matching pieces move, the rest fade |
| 13 | `VFadeIn` / `VFadeOut` | 178 / 54 | fade stroke and fill together |
| 14 | `FlashAround` / `FlashUnder` | 159 / 25 | a stroke that runs once around (or under) a term |
| 15 | `UpdateFromFunc` / `UpdateFromAlphaFunc` | 116 / 94 | drive anything from a function of time |
| 16 | `ShowIncreasingSubsets` | 103 | reveal a list's items in turn |
| 17 | `ChangeDecimalToValue` / `CountInFrom` | 58 / 32 | animate a number |
| 18 | `MoveAlongPath` | 33 | follow a curve |
| — | `Indicate` | 26 | scale ×1.2, turn yellow, and back: **rare**; emphasis is a rectangle or a flash |

## 7. Idioms

- **Emphasis is drawn, not jiggled**: `SurroundingRectangle` (730) drawn
  with `ShowCreation`, usually yellow; `FlashAround` (159); `Brace` with a
  label (300).
- **Colour the variables inside the formula** (`t2c`, 534 times): the same
  quantity keeps the same colour in every equation and on the graph.
- **Back-stroke behind text** (`set_backstroke`, 302): a black stroke under
  text that sits on a graphic, so it stays legible.
- **Continuity over replacement**: a term is lifted out of one equation into
  the next (`TransformFromCopy`), an equation is rearranged in place
  (`TransformMatchingTex`), a shape morphs into the next. Things rarely
  vanish and reappear.
- **Driven by a parameter**: `ValueTracker` (420) with updaters
  (`add_updater` 1,170, `always_redraw` 126): animate one number, and
  everything that depends on it follows (a point on a curve, its label, a
  tangent line, a `DecimalNumber`).
- **The camera moves**: `frame.animate` 1,287 and `reorient` 1,047 times;
  zooming into a detail and back out is a core gesture.
- **Common objects**: `Arrow` (875), `Vector` (354), `Axes` (233),
  `DecimalNumber` (154), `NumberPlane` (82), `NumberLine` (61).
- **Not reproduced**: the Pi creatures (3b1b's characters), the banner,
  logo and end screen in `custom/`.

## 8. How the engine reproduces this

The `motion` library (assets/motion/) ports manimgl's own code rather than
imitating its output, so the standards above are its defaults, not a style
to remember. `references/verification.md` records how each piece was checked
against manim itself.

| manim | motion |
|---|---|
| frame, units | one `<svg>` per slide, viewBox the 14.22 × 8 frame, y up; 1 unit = 135 px at 1080p; stroke width `w` is `0.01 w` units of a default-scale frame, so strokes keep their screen width when the camera zooms |
| points | manim's quadratic Bézier point lists, its curve insertion, path alignment, partial paths and arc paths, ported line for line |
| `Tex` | MathJax 4 SVG (`fontCache: 'none'`, New Computer Modern) flattened to one VMobject per glyph, scaled so a `0` is `font_size / 144` units, centred, white; fraction bars trimmed to TeX's width; parts selected by `data-latex` or `\class{name}{…}` |
| `TexText` | MathJax `\text{}`: the same Computer Modern as the formulas |
| `Write`, `ShowCreation`, `FadeIn`, `Transform`, … | the animation classes themselves, with manim's begin / interpolate / finish lifecycle, sub-alphas, lag ratios, run times and rate functions |
| `TransformMatchingTex` | glyphs matched by their TeX symbols, longest common runs first, then by shape; the rest fade to or from the other formula's centre |
| `ValueTracker` + updaters, `always_redraw` | the same: updaters run every frame, with `dt` |
| camera moves | `scene.frame` is a mobject; `.animate` it like any other |
| one `self.play` group between clicks | one step: `await s.next()` marks the click, which becomes a reveal.js fragment; forward plays the step, any other move rebuilds its end state at once |
