# Format Pathways: Plugins, Fallbacks & Web Hosting

Every deck follows the same **House Design System** in `SKILL.md` (16:9 pure
white `#FFFFFF` default, title top-left + `#1973EB` blue dash, Noto Sans,
figure-first minimal text, `#C00000` emphasis, zero em-dashes, no speaker notes).
Only the delivery mechanics change by format and host capabilities.

---

## 1. Decision Matrix

Ask the user upfront (unless already specified): **Google Slides**, **PowerPoint
(PPTX)**, **PDF**, or **Web-based animated (reveal.js + `motion`)**.

| Requested format | If host has a matching plugin / tool | If no plugin is present ("current mode") |
|---|---|---|
| **Google Slides** | Use the host's Google Slides plugin (e.g., Antigravity's `gslides` CLI/skill, or a Google Slides MCP/connector) with house design overrides below | **Disclose missing/unauthenticated plugin and confirm before substituting.** On confirmation: **Claude** → Claude Slides artifact (exportable to Google Slides); **Other hosts** → house-style static HTML rendered to `deck.pdf` via `new_deck.py --mode static --theme light` + `render_deck.py` |
| **PowerPoint (PPTX)** | Use the host's PPTX plugin/skill/export (e.g., Claude Slides export or native `pptx` skill) with house design overrides below | **Disclose missing plugin and confirm before substituting.** On confirmation: same fallback as Google Slides above |
| **PDF** | **Current mode** — **Claude**: Claude Slides native artifact exported to PDF. **Other hosts (Antigravity, Codex)**: house-style HTML/reveal.js deck (`new_deck.py --mode static --theme light`) rendered to `deck.pdf` via `scripts/render_deck.py` | Same as left |
| **Web-based animated** | **Animated pathway** — reveal.js + bundled `motion` SVG engine (`scripts/new_deck.py --mode animated`), checked with `check_scenes.py` and rendered to PNGs + `deck.pdf` via `render_deck.py` | Same as left |

---

## 2. Google Slides Plugin Pathway (e.g., `gslides`)

When the host provides a Google Slides plugin (such as Antigravity's `gslides`
CLI), follow the plugin's mechanics (auth, permissions, batch JSON, image
uploads, thumbnail export) while **overriding** all of its generic styling tips:

| Generic plugin advice (IGNORE) | House rule (ENFORCE) |
|---|---|
| Dark/light "sandwich" themes, muted palettes | Pure `#FFFFFF` background, `#000000` text, `#1973EB` dash, `#C00000` warning emphasis |
| Cards, rounded rectangles, stat callout boxes, accent bars | One figure per content slide (35–60 % of canvas), 2–5 short labels with thin black arrows, one bold takeaway |
| Roboto / Montserrat / Oswald | `Noto Sans` (available natively in Google Slides) |
| `set-notes` on every slide | No speaker notes unless the user explicitly asks |
| Bullet lists on content slides | No bullets outside Summary, Agenda, and Acknowledgements |

### Coordinate Conversion: House Canvas (1920 × 1080 px) → Google Slides (720 × 405 pt)

Standard 16:9 Google Slides decks use **10 × 5.625 inches = 720 × 405 pt**
(`1 px = 0.375 pt`, i.e. multiply every house pixel coordinate by `3/8`). When
editing an existing deck, inspect its actual `pageSize` first via
`gslides readonly info <PRES_ID> --json`:

| Element | House px (1920 × 1080) | Google Slides pt (720 × 405) |
|---|---|---|
| Content title | `x: 144, y: 48, w: 1632`, `80 px` (weight 400) | `x: 54, y: 18, w: 612, h: 36`, `font_size: 30`, `bold: false` |
| Blue house dash | `x: 156, y: 156, w: 154, h: 12`, `#1973EB` | `RECTANGLE` `x: 58.5, y: 58.5, w: 57.75, h: 4.5`, `#1973EB`, no outline |
| Slide number | `x: 1702, y: 1000, w: 114`, `24 px` right | `x: 638.25, y: 375, w: 42.75, h: 16`, `font_size: 9`, right-aligned |
| Credit line | `x: 144, y: 1000`, `24 px` | `x: 54, y: 375, w: 450, h: 16`, `font_size: 9` |
| Main takeaway / label | `48 px` / `40 px` / min `36 px` | `font_size: 18` / `15` / min `13.5` |
| Content area | `x: 48–1872, y: 202–994` | `x: 18–702, y: 75.75–372.75` |
| Thin black arrow | `3 px` black connector | `add-line`, `color: "#000000"`, `line_weight: 1.125`, `end_arrow: "FILL_ARROW"` |

**Workflow with `gslides`:**
1. Run `python3 scripts/profile.py` to load identity, logos, headshots, and closing formula.
2. Delete the default title placeholders (`i0`, `i1`) on slide `p` in the first batch.
3. Build slides in one `gslides mutate batch` call using placeholder `"id"` values; insert figures/trimmed logos via `insert-image-from-file` (preserving exact aspect ratio).
4. Export thumbnails (`gslides readonly export-thumbnail`) for every slide and visually inspect them for alignment, title wrapping, whitespace padding on logos, and text overlap.

---

## 3. PowerPoint (PPTX) Plugin Pathway

When the host provides a PPTX plugin or skill (or Claude Slides export):
- Standard 16:9 widescreen PPTX canvas is **13.333 × 7.5 inches** (`1 in = 144 px`, `1 pt = 2 px` — exact 2:1 division of house px: `80 px` title = `40 pt`, `48 px` label = `24 pt`, `24 px` credit = `12 pt`, left margin `144 px = 1.0 in`).
- Enforce every house design rule (pure white `#FFFFFF`, Noto Sans, regular-weight one-line Title Case title, `#1973EB` blue dash, figure-first, no bullets outside summary, no speaker notes).
- For equations, use native editable PowerPoint math or outline SVGs from `scripts/latex_to_svg.py` (never raster screenshots).
- Render slides to PNGs (via LibreOffice + `pdftoppm` or the host's preview) and visually inspect every slide before handing over.

---

## 4. PDF Fallback ("Current Mode")

- **On Claude**: Build a Claude Slides native artifact starting from the author's template ([references/claude-slides.md](claude-slides.md)), run `scripts/check_deck.py`, and export to PDF (or PPTX / Google Slides) from Claude.
- **On Antigravity, Codex, or other hosts without Claude Slides**:
  1. Scaffold a static house-style HTML deck:
     ```bash
     python3 scripts/new_deck.py talk/ --title "Talk Title" --mode static --theme light
     ```
  2. Author `<section>` slides in `talk/index.html` using the exact 1920 × 1080 px house geometry ([references/slide-types.md](slide-types.md)) and trimmed PNG figures/logos under `talk/assets/`.
  3. Render PNGs and `deck.pdf`, and verify title-wrap and layout:
     ```bash
     uv run --with playwright --with pillow scripts/render_deck.py talk/ talk-out/ --pdf-out talk-out/deck.pdf
     ```
  4. Visually inspect the rendered PNGs before handing over `deck.pdf`.

---

## 5. Web-Based Animated Pathway (reveal.js + `motion`)

1. **Storyboard & Shared Spec first**:
   - Propose the beat list (one idea per slide, clicks in plain sentences) plus a **Shared Notation & Color Sheet** (exact symbols such as `x_test` / `D_train`, acronym first-use slides, and distinct colors for data series vs `#C00000` emphasis).
   - Once approved, draft the **full deck** first and open a live preview rather than stopping slide by slide.
2. **Scaffold**:
   ```bash
   python3 scripts/new_deck.py talk/ --title "Talk Title" --theme light
   ```
   - `--theme light` (default) uses the house look (white, Noto Sans, blue dash, slide numbers); `--theme dark` uses 3Blue1Brown's black canvas and manim palette.
   - Subtle Reveal edge arrows, progress bar, and a collapsible slide-index menu drawer (`☰`) are enabled by default (`--no-controls` disables them; `render_deck.py` hides them cleanly in `deck.pdf`).
   - `.nojekyll` is written automatically for GitHub Pages.
3. **Modular scenes for large talks**:
   - For decks with more than ~5 slides (or parallel authoring), split scenes into `talk/scenes/slide01_cover.js`, `slide02_....js`, and re-export them from `talk/scenes.js`. `scripts/check_scenes.py` lints `scenes.js` and every imported `scenes/*.js` module recursively.
   - Give every slide — including Cover, Acknowledgements, and Summary — coherent entrance motion so no slide feels abruptly static.
   - Keep curves and scientific illustrations smooth (high vertex count); use `Tex.create(..., { flatten: true })`, `flattenVMobjects(...)`, opt-in `DashedLine(..., { singlePath: true })` for static gridlines, and `ImageMobject` to maintain ≥ 30 fps instead of coarsening geometry.
4. **Lint, render, and inspect**:
   ```bash
   python3 scripts/check_scenes.py talk/
   uv run --with playwright --with pillow scripts/render_deck.py talk/ talk-out/ --playback
   ```
   `render_deck.py` checks settled states, **mid-animation frames** (`@0.25`, `@0.50`, `@0.75`), HTML title wrapping onto `.title-dash`, console errors, FPS, and exports `talk-out/deck.pdf`. Always visually inspect the PNGs.
5. **Live preview (avoid wedged port 8000)**:
   - Start `python3 -m http.server --directory talk 0` (the OS picks an unused ephemeral port; read the printed port and open it in the browser).
6. **Publishing to GitHub Pages / Cloudflare**:
   - Before pushing an update to a static host or CDN, stamp a fresh cache-busting query token so browsers never pair new `index.html` with a stale cached `scenes.js`:
     ```bash
     python3 scripts/new_deck.py talk/ --cache-bust
     ```
   - Verify the remote uses SSH (`git@github.com:...`) rather than unauthenticated HTTPS before pushing, and run network/push commands from the main agent rather than background workers.

---

## Sources

- **[Google Slides REST API — Presentations resource](https://developers.google.com/workspace/slides/api/reference/rest/v1/presentations)**: standard 16:9 widescreen `pageSize` (`720 × 405 pt`) and `batchUpdate` geometry conventions.
- **Antigravity `gslides` plugin** (`antigravity-plugins-official/plugin/gslides`, reviewed v0.0.10 CLI reference): `gslides mutate batch`, placeholder `"id"` resolution, default slide `p` / `i0` / `i1` removal, `insert-image-from-file`, and `readonly export-thumbnail` commands documented in §2.
- **Claude Slides artifact format** (Anthropic): documented in [claude-slides.md](claude-slides.md).
