---
name: slides-style
description: >-
  Unified scientific presentation skill enforcing the author's 16:9 house
  design system across Google Slides, PowerPoint (PPTX), PDF, and web-based
  3Blue1Brown-style animated decks (reveal.js + manim-ported SVG motion
  engine). Asks upfront which target format the user wants when starting a new
  deck (unless specified), routes Google Slides and PPTX through host plugins
  when available while enforcing house design rules, and uses built-in pathways
  for PDF, animated decks, or confirmed fallbacks when no plugin exists.
  Enforces white chrome (Title Case title, blue dash, slide number),
  figure-first zero-clutter layouts, Noto Sans 36-48 px labels, native/MathJax
  math, and automated layout verification. Default for every deck, talk, slide,
  or animated explainer ("slides", "deck", "talk", "presentation", "Google
  Slides", "PPTX", "PDF slides", "3b1b", "manim", "reveal.js", "slides-style").
  Not for posters, standalone videos, or standalone figures (plot-style).
license: MIT
metadata:
  version: "1.0.0"
---

# Slides Style: Figure-First Talks, Static or Animated

## Overview

Every talk — whether delivered in Google Slides, PowerPoint, PDF, or as an
animated reveal.js web deck — shares one core philosophy: **the figure is the
slide, and text only annotates it**. A figure or live visual occupies most of
the canvas; a few short labels or arrows guide the eye; one bold phrase states
the takeaway; a small credit names the source. Bullets, cards, icons, prose
paragraphs, em-dashes, and LLM-coded filler phrases are absent.

**Public skill, private profile.** The design rules and animation engine are
public. Who gives the talk (name line, bilingual script, email, affiliation,
logos, headshots, hero images, template deck) lives outside this repository in
`~/.research-harness/profile/slides/`: run `python3 scripts/profile.py` first
([references/profile.md](references/profile.md)).

All geometry is defined on the **1920 × 1080 px canvas** (`144 px/in`,
`1 pt = 2 px`; in the `motion` SVG engine, `14.22 × 8` units with `1 unit =
135 px` and origin at centre; in Google Slides, `720 × 405 pt` with `1 px =
0.375 pt`).

---

## Step 1: Choose Format & Route Pathway

<HARD-GATE>
When starting a **new** deck (unless the user already specified the target
format in their prompt), **ask the user upfront** which format they want:

1. **Google Slides**
2. **PowerPoint (PPTX)**
3. **PDF**
4. **Web-based animated (reveal.js + 3Blue1Brown-style SVG animation)**

Do not assume a format silently. Once the format is chosen, check what plugins
or native deck tools the current host platform provides and follow the routing
table below. If the user explicitly asked for **Google Slides** or **PowerPoint
(PPTX)** and no matching plugin is installed or authenticated on the host,
**disclose that limitation and get the user's confirmation** before
substituting a fallback deliverable (Claude Slides or static PDF).
</HARD-GATE>

| Format | Host has matching plugin / tool | No plugin present ("current mode") |
|---|---|---|
| **Google Slides** | Use the host's Google Slides plugin (e.g., Antigravity `gslides`, Google Slides MCP) for mechanics + **override its styling** with our House Design System ([references/pathways.md](references/pathways.md)) | **Claude**: Claude Slides native artifact (export from Claude). **Other hosts**: static house-style HTML deck (`scripts/new_deck.py --mode static --theme light`) rendered to `deck.pdf` via `scripts/render_deck.py` |
| **PowerPoint (PPTX)** | Use the host's PPTX plugin/skill/export for mechanics + enforce our House Design System ([references/pathways.md](references/pathways.md)) | Same as Google Slides fallback above |
| **PDF** | **Current mode**: **Claude** → Claude Slides native artifact exported to PDF; **Antigravity / Codex / other hosts** → static house-style HTML deck (`scripts/new_deck.py --mode static --theme light`) rendered to `deck.pdf` via `scripts/render_deck.py` | Same as left |
| **Web-based animated** | **Animated pathway**: reveal.js + bundled `motion` SVG engine (`scripts/new_deck.py --mode animated`), light house theme (`--theme light`, default) or 3b1b dark theme (`--theme dark`), plus `deck.pdf` handout export | Same as left |

<HARD-RULE>
This skill is the DEFAULT for every slide deck you make, edit, animate, or
review. Its design rules **override** generic guidance from host slide plugins
(Claude Slides design notes, `gslides` card/sandwich themes, PPTX templates).
Where a talk must use a collaboration's official template (DESI, conference
master), keep only that template's background, logo, and title position and
apply every other rule here.
</HARD-RULE>

| Generic plugin advice (ignore) | House rule (enforce) |
|---|---|
| Dark/light sandwich themes, muted palettes | Pure `#000000` on pure `#FFFFFF` (except explicit 3b1b `--theme dark`) |
| Never put an accent line under titles | The short `#1973EB` blue dash under every content title **is** the house motif |
| Cards, tiles, icon rows, stat callouts | Every content slide leads with a **figure** or visual; no cards, icons, or callouts |
| Two typefaces / Roboto / Montserrat | One humanist sans, **Noto Sans**, for all slide text (Computer Modern in dark 3b1b) |
| Speaker notes on every slide | **No speaker notes** unless the user asks |
| Wide 128 px margins | Figures breathe out to 48 px from the edges, maximizing canvas space |

---

## House Design System (All Formats)

### Canvas, chrome, and full-canvas spacing

<HARD-RULE>
16:9, pure white `#FFFFFF` background (unless `--theme dark`), no decoration.
Every content slide carries the house chrome and nothing else: title top-left,
short blue dash under it, and small slide number bottom-right. Title,
statement, quote, and divider slides carry no slide number. Pin every element
so geometry is exact and checkable.
</HARD-RULE>

| Element | Geometry (1920 × 1080 px) |
|---|---|
| Title (`h2`) | left `144`, top `48`, width `1632`, `80 px`, weight `400`, line-height `1.1` (must stay 1 line, never wrapping onto dash) |
| Blue dash | left `156`, top `156`, `154 × 12`, `#1973EB` |
| Slide number | `24 px`, right-aligned, left `1702`, top `1000`, width `114` (right edge `1816`) |
| Credit line | `24 px`, left `144`, top `1000` (or right-aligned to `1816`) |
| Content area | `x: 48–1872`, `y: 202–994` (in `motion` light theme: `y < 2.5` units) |
| Guide lines | `x = 144` (title left), `x = 960` (centre), `x = 1776` & `1816` (right edges) |

No footers, dates, logo strips, gradients, colour bars, sidebars, cards,
icons, drop shadows, or slide transitions. Use the full 16:9 canvas generously
("Apple keynote" breathing room — maximize figure and font sizes rather than
shrinking content into small boxes).

### Typography & colour

<HARD-RULE>
Noto Sans for all text (Noto Sans Bengali / CJK where co-author names require
them; Latin Modern Math / MathJax New Computer Modern for math). Content titles
are regular weight (`400`), Title Case, one line, no trailing period. Every
text element is `≥ 36 px` except `24 px` credits/citations/numbers and `32 px`
acknowledgement captions. Text never shrinks to cram prose: cut words or split
the slide.
</HARD-RULE>

| Role | px (1920×1080) | Weight |
|---|---|---|
| Deck title (cover) | `88` | lead phrase bold, rest regular (or 1 blue keyword, never both) |
| Content title / statement | `80` | regular (`400`) |
| Takeaway, summary item, main label | `48` | regular + **bold key phrase** |
| Crowded label / smallest label | `40` / `36` | regular |
| Acknowledgement headshot caption | `32` | **name** and **institution** bold |
| Credit, citation, slide number | `24` | regular |
| Display equation | `56–80` | — |

- **Black `#000000` on white `#FFFFFF`**; **Red `#C00000`** sparingly for one
  warning/shock (never collide `#C00000` with a red data curve!); **Blue
  `#1973EB`** for the dash and at most one title keyword; **Green `#1AC16E`**
  underlined for links.
- Drawn shapes matching figures use matplotlib's `tab10` (`C0–C3`: `#1F77B4`,
  `#FF7F0E`, `#2CA02C`, `#D62728`).

### Visual-first & zero-clutter discipline

<HARD-RULE>
Let the visuals do the storytelling — the speaker will talk through the slide.
- No bulleted lists outside Summary, Agenda, and Acknowledgements (max 3–5
  one-sentence items, one level, each with a bold key phrase).
- Aim for ≤ 30 words on a content slide (`60` is the ceiling).
- **Never add** redundant subtitles, explanatory pill badges, callout boxes,
  axis prose ("input X"), prose em-dashes (`—`), or LLM-coded tagline filler
  (e.g., *"No retraining · No reweighting"*).
- **Define acronyms before using them in titles** (introduce *photometric
  redshifts (photo-z's)* or *Tabular Foundation Models (TFMs)* before a later
  title uses `photo-z` or `TFM`).
- **No speaker notes** unless explicitly requested.
</HARD-RULE>

### Figures, assets, and equations

- **Figures cover 35–60 % of the slide.** Reuse paper figures as PNGs, or draw
  slide-specific figures with `plot-style` at half their on-slide inch size so
  9–12 pt font lands at 36–48 px. Size every image box to the image's exact
  aspect ratio. Never draw native slide charts or styled tables (tables are
  images/figures).
- **Trim transparent PNG padding** on logos before placing them so visually
  sized heights actually match (`Image.getbbox()` crop); inspect circular
  headshots so heads are never cropped and backgrounds match `#FFFFFF` with no
  box-shadow ring.
- **Equations are never screenshots of LaTeX.** Use Unicode math in Latin
  Modern Math or outline SVGs from `scripts/latex_to_svg.py` on static decks,
  and `await Tex.create(...)` (MathJax New Computer Modern) on animated decks.
- **Every citation must be real** (verified via `cite-check`) and borrowed
  figures must carry a `24 px` credit line.

### Slide vocabulary & alignment

Twelve reusable slide types live in [references/slide-types.md](references/slide-types.md):
`cover`, `acks`, `statement`, `quote`, `content` (figure + annotation), build
sequence (duplicated slides on static decks; `await s.next()` clicks on
animated decks), two-panel comparison, annotated equation, paper anchor (title
boxed in `4px solid #c00000`), code screenshot (`5–8` lines + Docs/Tutorial
links), `summary` (+ closing formula, QR code, and optional live talk link),
and `extra` backup divider.

Lay every static slide on shared lines (`x = 144`, `960`, `1776`, `1816`),
keep repeated elements at identical coordinates across slides, and run
`scripts/check_deck.py` (Claude Slides) or thumbnail inspection (`gslides` /
PPTX / static PDF) until zero ERRORs and zero alignment warnings remain.

---

## Animated Pathway (reveal.js + `motion` SVG Engine)

When the user chooses **Web-based animated**, each slide is an async JS scene
built with our manimgl-ported SVG engine (`assets/motion/`, verified against
manim in [references/verification.md](references/verification.md); API in
[references/engine-api.md](references/engine-api.md); 3b1b standards in
[references/manim-standards.md](references/manim-standards.md)).

### Themes

| | `light` (default — house look) | `dark` (3Blue1Brown look) |
|---|---|---|
| Ground / ink | `#FFFFFF` / `#000000` | `#000000` / `#FFFFFF` |
| Highlight (`COLORS.YELLOW`) | `#C00000` (house red) | `#FFFF00` |
| Shapes (`BLUE`, `RED`, …) | matplotlib `tab10` | manim palette |
| Text | HTML in Noto Sans (title, dash, labels, slide number) | `TexText` (Computer Modern) inside scene |
| Scene safe band | `y < 2.5` units (below title + dash) | full `14.22 × 8` frame |

### Authoring rules & performance

<HARD-RULE>
`scripts/check_scenes.py` enforces these across `scenes.js` and all imported
`scenes/*.js` modules:
- `unknown-scene`: every `<section data-scene="x">` has an exported `x`.
- `sync-scene`: every scene is an `async function`.
- `missing-await`: every `s.play`, `s.wait`, and `s.next` is awaited.
- `sync-tex`: build formulas with `await Tex.create(...)` / `TexText.create(...)`.
- `timer`: never use `setTimeout`, `setInterval`, `requestAnimationFrame`,
  `Date.now`, or `performance.now` inside scenes.
- `raw-color` (warn): use `COLORS` names so themes re-ink cleanly.
- `tex-pitfall` / `em-dash` (warn): escape `%` as `\%`, avoid `---` and `—`,
  and write `\AA{}` before letters.
</HARD-RULE>

- **Smooth geometry AND ≥ 30 fps**: Never coarsen scientific shapes or curves
  into chunky low-vertex polygons to hit FPS. Instead, pass `{ flatten: true }`
  on static/fade-only `Tex`/`TexText` labels, use `flattenVMobjects(...)` on
  consecutive same-style opaque dots/grids, pass `{ singlePath: true }` on
  static background `DashedLine`s, rely on `SvgRenderer`'s exact-snapshot path
  caching, and use `ImageMobject` for raster/SVG logos & photos inside scenes.
- **Open curves**: Use `setStrokeOpacity(a)` or `fade(d)` — never
  `setOpacity(a > 0)` — so open curves don't acquire unwanted fills.
- **Coherent motion**: Animate every slide (including Cover, Acknowledgements,
  and Summary) so no slide feels abruptly static.
- **Continuity & rhythm**: Prefer `TransformMatchingTex`, `TransformFromCopy`,
  `ValueTracker` + `alwaysRedraw`, `FlashAround` / `SurroundingRectangle`,
  `FadeIn(m, { shift: [0, 0.25] })`, 1–2 s `smooth` plays, ≤ 8 s per click.

---

## End-to-End Workflow

1. **Ask target format** (Google Slides / PPTX / PDF / Web-based animated) if
   not already stated; confirm light house theme vs dark 3b1b for animated.
2. **Run `python3 scripts/profile.py`** to locate identity, logos, headshots,
   and template deck. With `source: example`, say so once and keep placeholders
   bracketed.
3. **Plan once, lock the spec**: Present the slide outline / click storyboard
   **plus a Shared Notation & Color Sheet** (exact subscripts like `x_test` /
   `D_train`, acronym introductions, and non-colliding series vs emphasis
   colours).
4. **Draft the full deck first, then iterate visually**: Once the outline is
   approved, gather/trim all figures and logos, build the complete initial
   draft (splitting animated scenes into `scenes/*.js` for talks > 5 slides),
   and open a live visual preview (`python3 -m http.server --directory talk 0`
   so port `8000` never collides).
5. **Verify before handing over**:
   - **Claude Slides**: `python3 scripts/check_deck.py <root>` (0 ERRORs, 0
     near-miss/drift/spacing/overlap/arrow warnings; report alignment score).
   - **Google Slides / PPTX**: export slide thumbnails and visually inspect
     every slide for alignment, title wrapping, logo padding, and overlap.
   - **Web animated / static PDF**: run `python3 scripts/check_scenes.py talk/`
     and `uv run --with playwright --with pillow scripts/render_deck.py talk/
     talk-out/ --playback` (checks settled states, mid-animation frames, HTML
     title-wrap, FPS, and exports `deck.pdf`), and **visually inspect the PNGs**.
   - **Web hosting (GitHub Pages / Cloudflare)**: run
     `python3 scripts/new_deck.py talk/ --cache-bust` before pushing so stale
     CDN-cached ES modules never blank the page.
6. **Report**: slides built, verification score/checks, exported PDF/URL, any
   missing user assets, and any intentional rule override.

---

## Interaction With Other Skills

- **plot-style**: draws matplotlib figures at half on-slide inch size.
- **cite-check**: verifies every paper citation on a slide.
- **co-writer**: for prose manuscripts; slide copy stays in the short
  visual-annotation register above.
- **Host plugins (`gslides`, Claude Slides, PPTX)**: supply delivery mechanics;
  this skill governs design, geometry, and verification.

---

## Files

| Path | Contents |
|---|---|
| `references/pathways.md` | Format routing, `gslides` / PPTX coordinate tables & overrides, PDF fallback, web hosting & cache-busting |
| `references/slide-types.md` | 12 slide-type recipes in 1920 × 1080 px geometry |
| `references/claude-slides.md` | Claude Slides template mechanics, faces, chrome, equations |
| `references/profile.md` | Private profile (`~/.research-harness/profile/slides/`), assets manifest |
| `references/engine-api.md` | `motion` JS engine API (`Tex`, `ImageMobject`, `flattenVMobjects`, `startDeck`) |
| `references/manim-standards.md` | 3Blue1Brown timing, easing, and vocabulary counts |
| `references/verification.md` | Numerical and pixel parity checks against `3b1b/manim` |
| `scripts/profile.py` | Resolves private profile, template backup, and assets folder |
| `scripts/check_deck.py` | House-rule and pixel-alignment checker for Claude Slides files |
| `scripts/latex_to_svg.py` | Outline SVG display math via `latex` + `dvisvgm` |
| `scripts/new_deck.py` | Scaffolds animated or static-PDF web decks (vendored offline assets, `.nojekyll`, `--controls`, `--cache-bust`) |
| `scripts/check_scenes.py` | Static linter for `scenes.js` and modular `scenes/*.js` |
| `scripts/render_deck.py` | Headless Chromium renderer: PNGs, `deck.pdf`, title-wrap, mid-animation, and FPS checks |
| `assets/motion/` | Bundled JavaScript SVG motion engine (ported from `3b1b/manim`) |
| `assets/animated-template/` | Web deck templates (light house theme and dark 3b1b theme) |
| `assets/claude-slides-template/` | Placeholder Claude Slides template files |
| `assets/profile.example.json` | Placeholder profile schema |

---

## Sources

- **House presentation style**: measured from the XML of eleven of the author's
  talks (2021–2026; deck-by-deck evidence in private `slides/evidence.md`) and
  production lessons from Claude Slides and live reveal.js talks.
- **Typefaces & static math**: [Google Noto Sans & Noto Sans Bengali](https://fonts.google.com/noto)
  (SIL OFL 1.1), [GUST Latin Modern Math](https://www.gust.org.pl/projects/e-foundry/lm-math)
  (GUST Font License), and [dvisvgm](https://dvisvgm.de/) (GPL-3.0).
- **Animated motion engine**: ported from [3b1b/manim](https://github.com/3b1b/manim)
  (`manimgl`, commit `fafa083`, MIT, © 3Blue1Brown LLC), credited at the top of
  each module; usage counts from [3b1b/videos](https://github.com/3b1b/videos)
  (commit `31f8ffe`, CC BY-NC-SA 4.0 — conventions and counts only, no code
  copied; Pi creatures, logo, and end screens excluded); pixel-comparison
  harness inspired by [maloyan/manim-web](https://github.com/maloyan/manim-web).
- **Host deck formats & plugins**: Claude Slides artifact format (Anthropic;
  `references/claude-slides.md`), [Google Slides REST API](https://developers.google.com/workspace/slides/api/reference/rest/v1/presentations)
  (`720 × 405 pt` standard 16:9 `pageSize`), and the Antigravity `gslides`
  plugin (`antigravity-plugins-official/plugin/gslides`, reviewed v0.0.10)
  batch CLI reference documented in `references/pathways.md`.
- **Web runtime & rendering**: [reveal.js](https://revealjs.com/) `6.0.2`
  (MIT), [MathJax](https://www.mathjax.org/) `4.1.3` (Apache 2.0) with
  `@mathjax/mathjax-newcm-font`, `@fontsource/noto-sans` `5.3.1` (SIL OFL 1.1),
  [Playwright](https://playwright.dev/) (Apache 2.0), and
  [Pillow](https://python-pillow.org/) (HPND / MIT-CMU).
