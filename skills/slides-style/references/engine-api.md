# The motion Engine: API for Scene Authors

`motion` is manimgl, ported to JavaScript and drawn as SVG. Everything a
scene needs is exported from `motion/index.js`. If you know manim, you know
this API; the differences are listed first.

## Differences from manim

| manim (Python) | motion (JavaScript) |
|---|---|
| `class Euler(Scene): def construct(self)` | `export async function euler(s)` |
| `self.play(Write(eq))` | `await s.play(new Write(eq))` |
| `self.wait(2)` | `await s.wait(2)` |
| (a click, in presenter mode) | `await s.next()` |
| `Tex(R"e^{i\pi}")` | `await Tex.create(String.raw`e^{i\pi}`)` |
| `font_size=72`, `run_time=2`, `lag_ratio=0.1`, `rate_func=linear` | `{ fontSize: 72 }`, `{ runTime: 2 }`, `{ lagRatio: 0.1 }`, `{ rateFunc: linear }` |
| `self.play(anim, run_time=3)` | `await s.play(anim, { runTime: 3 })` (options last) |
| `mob.shift(2 * RIGHT + UP)` | `mob.shift([2, 1])`, or `mob.shift(add(mul(RIGHT, 2), UP))` |
| `UP`, `DL`, `ORIGIN` | the same names, as `[x, y]` arrays |
| `BLUE`, `YELLOW_E` | `COLORS.BLUE`, `COLORS.YELLOW_E` |
| `mob.animate.shift(UP).set_color(RED)` | `mob.animate.shift(UP).setColor(COLORS.RED)` |
| `self.frame` | `s.frame` |
| `snake_case` methods | `camelCase`: `next_to` is `nextTo`, `get_center` is `getCenter` |
| keyword arguments | one options object: `new Arrow(a, b, { buff: 0.1 })`, `new Circle({ radius: 2 })` |

Points are 2-D (`[x, y]`); there is no 3-D, no `Surface`, no camera
`reorient`.

## Scenes and steps

```js
export async function divergence(s) {
  const eq = await Tex.create(String.raw`\nabla \cdot \mathbf{E} = \frac{\rho}{\varepsilon_0}`, { fontSize: 72 });
  await s.play(new Write(eq));             // step 0: plays on entering the slide
  await s.next();                          // click
  await s.play(new FlashAround(eq.get(String.raw`\rho`)));  // step 1
}
```

- `s.play(...animations, options?)`: runs animations together; options
  `runTime`, `rateFunc`, `lagRatio` override each animation's own.
- `s.wait(seconds = 1)`: lets updaters run.
- `s.next()`: the boundary between steps. A slide with `n` calls has
  `n + 1` steps.
- `s.add(...)`, `s.remove(...)`, `s.bringToFront(...)`, `s.bringToBack(...)`,
  `s.clear()`: as in manim (removing a group member ungroups its siblings).
  Avoid calling `s.bringToFront` on children currently owned by a `LaggedStart`.
- `s.frame`: the camera. `s.frame.animate.scale(0.5).moveTo(p)` zooms in.
- `s.addUpdater(dt => ...)`: a scene-level updater.
- When multiple animations run in one `s.play(...)` with different `runTime` /
  `timeSpan` values, each animation's `alpha` is clamped to `[0, 1]`.

To show step `k`, the whole function runs again from the top with every
step before `k` completing instantly; so a scene must be a pure function of
its code: no randomness without a seed, no timers, no state kept between
runs.

## Mobjects

`Mobject` (points and family), `VMobject` (stroke and fill), `VGroup`,
`Group`, `VectorizedPoint`.

Position: `shift`, `moveTo(pointOrMobject, { alignedEdge })`, `center`,
`nextTo(target, direction, { buff, alignedEdge })`, `alignTo`, `toEdge`,
`toCorner`, `setX`, `setY`, `arrange(direction, { buff })`,
`arrangeInGrid(rows, cols, { buff })`, `replace`.
Size: `scale(f, { aboutPoint, aboutEdge })`, `stretch`, `rotate(angle,
{ aboutPoint })`, `flip`, `setWidth`, `setHeight`, `rescaleToFit`.
Read: `getCenter`, `getCorner`, `getTop`/`Bottom`/`Left`/`Right`,
`getWidth`, `getHeight`, `getBoundingBoxPoint`, `getFamily`, `at(i)`.
Style (VMobject): `setFill(color, opacity)`, `setStroke(color, width,
opacity)` (width may be an array: a tapered profile — array `strokeWidth` is
also accepted in the `VMobject` constructor), `setStrokeOpacity(opacity)`,
`setFillOpacity(opacity)`, `setColor`, `setOpacity` (sets both fill and stroke;
use `setStrokeOpacity` or `fade(darkness)` on open curves so they stay
unfilled), `fade(darkness)`, `setBackstroke(color = BLACK, width = 3)`,
`matchStyle`.
Performance: `flattenVMobjects(mobOrList, { mergeTranslucent = false })` and
`vgroup.flatten()` merge **consecutive** same-style opaque leaf `VMobject`s
into one multi-subpath `<path>` per contiguous run, preserving exact z-stacking
order and translucent compositing (ideal for dense scatter dots, grids, or
static diagrams to keep playback at 60 fps without coarsening geometry).
State: `copy`, `saveState` / `restore`, `become`, `generateTarget` (then
`MoveToTarget`), `addUpdater((m, dt) => ...)`, `clearUpdaters`,
`fixInFrame` (ignores camera moves: titles in a zooming scene).
Paths: `setPointsAsCorners`, `startNewPath`, `addLineTo`, `addSubpath`,
`insertNCurves`, `pointFromProportion`, `getArcLength`.

## Shapes

`Arc({ startAngle, angle, radius, arcCenter })`, `Circle({ radius })` (red),
`Dot({ point, radius })` (white), `Ellipse({ width, height })`,
`Annulus({ innerRadius, outerRadius })`, `Polygon(vertices)`,
`Polyline(vertices)`, `RegularPolygon({ n })`, `Triangle()`,
`Rectangle({ width, height })`, `Square({ sideLength })`,
`Line(start, end, { buff, pathArc })`, `DashedLine` (separate dash children by
default for exact partial animations and arc length; pass `singlePath: true`
on static background gridlines to emit one `<path>`), `Arrow(start, end,
{ buff })`, `Vector(direction)`,
`SurroundingRectangle(mob, { buff })` (yellow), `BackgroundRectangle(mob)`,
`Underline(mob)`, `SVGPathMobject(d)`, `ImageMobject(src, { width, height,
opacity, preserveAspectRatio, clipCircle })` (raster/SVG images positioned and
animated in scene coordinates, with `FadeIn`, `FadeOut`, `moveTo`, `.animate`).
`start`/`end` may be points or mobjects.

## Text and numbers

- `await Tex.create(latex, { fontSize = 48, color, t2c, flatten = false })`:
  display-style math, one VMobject per glyph. `t2c: { x: COLORS.BLUE }` colours
  every `x`. Pass `flatten: true` for static/fade-only labels (like axis ticks
  or table cells) to merge same-colour glyphs into one `<path>` per colour.
- `tex.get(key)`: the glyphs of every node whose TeX is `key` or that
  `\class{key}{...}` tags; `tex.getAll(key)`: one group per match.
  Tag what you will point at: `\class{flux}{\Phi_E}` then `eq.get("flux")`.
  (Do not pass `flatten: true` when using `Write`, `TransformMatchingTex`,
  `tex.get(...)`, `tex.getAll(...)`, or per-glyph `Transform`.)
- `await TexText.create(text, options)`: text in Computer Modern. Escape `%` as
  `\%`, avoid literal `---` and em-dashes, and write `\AA{}` before letters.
- `new DecimalNumber(value, { numDecimalPlaces = 2, includeSign, unit,
  fontSize })`, `.setValue(v)`: redraws in place. Digits must have been
  typeset once (any `Tex.create` does, or pass `tex: ["0123456789.-"]` to
  `startDeck`).
- `preloadTex([...])`: typeset ahead, after which `new Tex(...)` is
  allowed; scenes should still use `await Tex.create`.

## Coordinates

`NumberLine(xRange = [-8, 8, 1], { unitSize, width, includeNumbers,
bigTickNumbers })` with `n2p`, `p2n`, `addNumbers`.
`Axes({ xRange, yRange, width, height, axisConfig })` with `c2p(x, y)`,
`p2c(point)`, `getOrigin`, `getGraph(fn, { xRange, color })`,
`inputToGraphPoint(x, graph)`, `addCoordinateLabels()`,
`getAxisLabels("x", "y")`. `FunctionGraph(fn, { xRange })` (yellow),
`ParametricCurve(t => [x, y], { tRange: [t0, t1, step] })`.

## Animations

Creation: `Write`, `ShowCreation` (alias `Create`), `Uncreate`,
`DrawBorderThenFill`, `ShowIncreasingSubsets`, `ShowSubmobjectsOneByOne`.
Fading: `FadeIn(mob, { shift, scale })`, `FadeOut`, `FadeInFromPoint`,
`FadeOutToPoint`, `FadeTransform`, `FadeTransformPieces`, `VFadeIn`,
`VFadeOut`, `VFadeInThenOut`.
Transforming: `Transform(a, b, { pathArc })`, `ReplacementTransform`,
`TransformFromCopy`, `MoveToTarget`, `Restore`, `ApplyFunction`,
`FadeToColor`, `ScaleInPlace`, `ShrinkToCenter`, `mob.animate...`,
`TransformMatchingTex(a, b, { keyMap, matchedKeys })`,
`TransformMatchingShapes`, `TransformMatchingStrings`.
Growing: `GrowFromPoint`, `GrowFromCenter`, `GrowFromEdge`, `GrowArrow`.
Emphasis: `FlashAround`, `FlashUnder`, `Flash(point)`, `Indicate`,
`ShowPassingFlash`, `VShowPassingFlash`, `ShowCreationThenDestruction`,
`ShowCreationThenFadeOut`, `ShowPassingFlashAround`,
`ShowCreationThenFadeAround`.
Motion: `Rotate(mob, angle)`, `Rotating`, `MoveAlongPath(mob, path)`.
Driving: `ValueTracker(v)` with `getValue`/`setValue`, animated by
`tracker.animate.setValue(x)` or `ChangeValue(tracker, x)`;
`alwaysRedraw(() => mobject)`; `UpdateFromFunc`, `UpdateFromAlphaFunc`;
`ChangeDecimalToValue`, `CountInFrom`.
Grouping: `AnimationGroup(...anims, { lagRatio })`, `LaggedStart` (lag
0.05), `LaggedStartMap(fn, group, options)`, `Succession`.

Rate functions: `smooth` (default), `linear`, `rushInto`, `rushFrom`,
`slowInto`, `doubleSmooth`, `thereAndBack`, `thereAndBackWithPause`,
`runningStart`, `overshoot`, `notQuiteThere`, `wiggle`, `squishRateFunc`,
`lingering`, `exponentialDecay`.

## Deck startup (`startDeck`)

`startDeck({ theme, scenes, tex, numbers, controls, progress, menu, reveal })`
binds scenes to reveal.js. Setting `controls: true, progress: true, menu: true`
adds subtle edge arrows, a thin progress bar, and a collapsible slide-index
drawer (`☰`) hidden automatically during print and `render_deck.py` captures.
If a `data-scene` is missing from `scenes` (e.g. stale CDN cache), that slide
renders an inline error banner instead of blanking the entire deck.

## Not ported (yet)

`Brace` / `BraceLabel`, `NumberPlane`, `Text` (Pango fonts: use `TexText`),
`DashedVMobject` beyond `DashedLine`, 3-D, `Homotopy`,
`ApplyWave`, `FocusOn`, `CircleIndicate`, `TracedPath`. Build them from
shapes and updaters, or port them from manimgl (MIT) following the existing
modules, with a fixture test.
