---
name: slides-animated
description: >-
  Build a talk that tells its story in 3Blue1Brown-style animation, as a
  web deck: reveal.js slides whose figures are live SVG scenes drawn by a
  bundled engine ported from 3b1b's manim (manimgl) and checked against it
  number for number and pixel for pixel. Equations write themselves in and
  rearrange, graphs draw and are driven by a parameter, emphasis is a
  flash or a box, and every presenter click plays the next step. Two
  looks: 3b1b's dark one, or the author's house look from slides-style.
  Runs offline from one folder; exports a PDF of every step. Use when the
  user asks for an animated deck, a 3b1b / 3Blue1Brown / manim-style talk
  or explainer, "animate this derivation", animated equations or figures
  in slides, reveal.js slides, or "slides-animated". NOT for ordinary
  decks (slides-style builds those in the host's native format), for
  rendering videos, or for the figures themselves (plot-style).
license: MIT
metadata:
  version: "0.2.0"
---

# Slides Animated: The Story Moves

## Overview

There are two ways to make a deck for the author:

| Pathway | Skill | Output | When |
|---|---|---|---|
| Regular | `slides-style` | the host's native deck (Claude Slides, Google Slides, PowerPoint, PDF) | most talks: a figure per slide, a few labels |
| **Animated** | **this one** | a reveal.js web deck with SVG animation | when the argument is a process: a derivation, a mechanism, a quantity changing, a picture built up piece by piece |

An animated deck is written like a 3Blue1Brown video and presented like a
slide deck. Each slide is a **scene**: an async function that builds the
picture with manim's vocabulary (`Write`, `ShowCreation`,
`TransformMatchingTex`, `FadeIn(shift=UP)`, `ValueTracker` + updaters,
camera moves). Each `await s.next()` is a presenter click. Forward plays
the next step in real time; back, jumps, reloads and the overview rebuild
that step's end state exactly.

The engine, `assets/motion/`, is a JavaScript port of manimgl (MIT): its
point lists, alignment, rate functions, animation classes, timing defaults
and stroke rules, drawn as SVG. It is verified against manim itself, not
against a description of it (`references/verification.md`). So the 3b1b
standards in `references/manim-standards.md` are the engine's defaults,
not a style to imitate by hand.

## Workflow

1. **Storyboard first, in words.** List the beats: for each slide, the one
   idea, then the clicks, each a sentence ("the flux term flies out of
   Gauss's law into the integral"). A beat that is only a list of facts
   belongs in a `slides-style` deck instead. Show the storyboard to the
   user before writing code.
2. **Start the deck** from the template:
   ```bash
   python scripts/new_deck.py talk/ --title "Talk Title" --theme dark
   ```
   `--theme light` gives the house look (white, Noto Sans, title and blue
   dash, slide numbers) of `slides-style`. Name, affiliation and email come
   from the author's private profile (`slides/profile.json`, found as
   slides-style's `references/profile.md` describes), or stay as bracketed
   placeholders when none is installed; `--name`, `--affiliation` and
   `--email` override them. The script fetches the pinned reveal.js,
   MathJax and font files once (sha512-checked) into `talk/vendor/`, so
   the deck then runs with no network.
3. **Write the scenes** in `talk/scenes.js`, one exported async function
   per `<section data-scene="name">` in `talk/index.html`, using
   `references/engine-api.md`. Keep HTML for slide chrome and plain text;
   put anything that moves in the scene.
4. **Check the code**: `python scripts/check_scenes.py talk/`.
5. **Render and check every step**:
   ```bash
   uv run --with playwright --with pillow scripts/render_deck.py talk/ talk-out/ --playback
   ```
   It screenshots the end of every step (`talk-out/NN-K.png`), writes
   `talk-out/deck.pdf` (one page per step: the handout and the backup if
   the projector fails), and reports scenes off the frame, into the title
   band, overlapping formulas, over-long steps, console errors and
   playback under 30 frames a second. **Look at the PNGs**: the checks
   find collisions, not bad pacing or a muddled picture.
6. **Present**: `python -m http.server --directory talk 8000`, open
   `http://localhost:8000`, press F for full screen. Arrow keys and
   clickers step; R replays the current step; Esc is the overview.

## Authoring rules

<HARD-RULE>
These keep a scene rebuildable to any step. `scripts/check_scenes.py`
enforces the codes.

- `unknown-scene`: every `data-scene="x"` has an exported scene `x`.
- `sync-scene`: every scene is an `async function`.
- `missing-await`: every `s.play`, `s.wait` and `s.next` is awaited.
- `sync-tex`: formulas are built with `await Tex.create(...)` /
  `await TexText.create(...)`, never `new Tex(...)`.
- `timer`: no `setTimeout`, `setInterval`, `requestAnimationFrame`,
  `Date.now` or `performance.now` in scenes; time is `play` and `wait`.
- `raw-color` (warning): colours are `COLORS` names, so the theme can
  re-ink them; a hex value looks the same in both themes and may vanish in
  one.
</HARD-RULE>

## Animation standards

Measured from manim and 181,731 lines of 3b1b's 2022-2026 scenes
(`references/manim-standards.md`). The engine's defaults already follow
them; the choices left to the author:

- **Continuity over replacement.** Rearrange an equation in place
  (`TransformMatchingTex`), lift a term into the next equation
  (`TransformFromCopy`), morph one shape into the next. Things rarely
  vanish and reappear.
- **Emphasis is drawn, not jiggled**: `FlashAround`, or a
  `SurroundingRectangle` with `ShowCreation`, in YELLOW. `Indicate` is rare.
- **Colour the variables inside the formula** (`t2c`), and keep each
  quantity's colour the same in every equation and on the graph.
- **Drive with a parameter**: one `ValueTracker`, and everything that
  depends on it (a dot on a curve, its label, a readout) follows through
  updaters or `alwaysRedraw`.
- **Rhythm: play, then let it sit.** Plays of 1-2 s (`smooth` easing),
  `linear` only for continuous motion; stagger groups with `lagRatio`
  0.1-0.5; one idea per click; a step over about 8 s loses the room.
- **FadeIn with a small shift** (`{ shift: [0, 0.25] }`), not a bare fade.
- **Zoom for detail**: `s.frame.animate.scale(0.5).moveTo(p)`, then back.

## Themes

| | dark | light |
|---|---|---|
| Look | 3Blue1Brown: black, manim's palette | the house look of `slides-style` |
| Ground, ink | `#000000`, white | `#FFFFFF`, black |
| Highlight (`YELLOW`) | `#FFFF00` | red `#C00000` |
| Shapes (`BLUE`, `RED`, `GREEN`, ...) | manim's | matplotlib's tab10 (C0 `#1F77B4`, ...) |
| Text | in the scene: `TexText` (Computer Modern) | HTML in Noto Sans: title, dash, labels, slide number |
| Scene area | the whole frame | below the title: y < 2.5 units |

`setTheme` rewrites the `COLORS` table before any scene is built, so every
default and every colour interpolation stays inside the theme. On light
slides the house rules of `slides-style` apply to the HTML (title in Title
Case, 36 px minimum, no bullets outside the summary); `render_deck.py`
reports scene content that reaches into the title band.

## Files

| Path | What |
|---|---|
| `assets/motion/` | the engine (copied into each deck): `core`, `mobject`, `shapes`, `coordinates`, `tex`, `animation`, `scene`, `player`, `render`, `theme`, `deck`; `index.js` exports it all |
| `assets/template/` | the template deck, both themes |
| `scripts/new_deck.py` | start a deck; vendors pinned reveal.js 6.0.2, MathJax 4.1.3, New Computer Modern, Noto Sans |
| `scripts/check_scenes.py` | static checks of the authoring rules |
| `scripts/render_deck.py` | every step to PNG and PDF, layout and playback checks |
| `references/engine-api.md` | the API, and how it differs from manim's |
| `references/manim-standards.md` | 3b1b's look, timing, easing and vocabulary, with counts |
| `references/verification.md` | how the engine was checked against manim |
| `tests/` | `npm test` (Node tests against manim's own numbers); `tests/reference/` regenerates fixtures and the pixel comparison |

## Sources

Engine code is ported from [3b1b/manim](https://github.com/3b1b/manim)
(MIT, © 3Blue1Brown LLC), credited at the top of each module. Usage counts
come from [3b1b/videos](https://github.com/3b1b/videos) (CC BY-NC-SA 4.0):
conventions and counts only, no code copied. The 3b1b Pi creatures, logo
and end screens are not reproduced.
