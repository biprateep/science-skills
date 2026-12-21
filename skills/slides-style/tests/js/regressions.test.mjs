// Regression tests for motion engine bugs, performance fixes, and
// cross-model adversarial breaker findings.

import assert from "node:assert/strict";
import test from "node:test";

import * as A from "../../assets/motion/animation.js";
import { COLORS, PI, smooth } from "../../assets/motion/core.js";
import { Group, VGroup, flattenVMobjects } from "../../assets/motion/mobject.js";
import { fixedClock, runScene } from "../../assets/motion/player.js";
import { drawItems, pathData, renderSvg } from "../../assets/motion/render.js";
import { Scene, ValueTracker } from "../../assets/motion/scene.js";
import * as S from "../../assets/motion/shapes.js";
import { Tex, setTexConverter } from "../../assets/motion/tex.js";
import { nodeConverter } from "./mathjax-node.mjs";

setTexConverter(nodeConverter());

test("mixed runTime and longer timeSpan clamps alpha to [0, 1] without overshoot", async () => {
  const seen = [];
  const renderer = {
    render(scene) {
      const sq = scene.mobjects[0];
      if (sq) seen.push(sq.getCenter()[0]);
    },
  };
  await runScene(async (s) => {
    const sq = new S.Square();
    const other = new S.Circle();
    s.add(sq);
    await s.play(
      sq.animate({ runTime: 1.0, rateFunc: smooth }).shift([-3, 0]),
      new A.FadeIn(other, { timeSpan: [0.4, 2.0] }),
    );
  }, { target: 0, animate: true, clock: fixedClock(20), renderer });
  assert.ok(seen.length > 10);
  assert.ok(seen.every((x) => x >= -3.0001 && x <= 0.0001), `overshot: min=${Math.min(...seen)}, max=${Math.max(...seen)}`);
  assert.ok(Math.abs(seen.at(-1) - -3) < 1e-6);
});

test("zero-duration timeSpan does not produce NaN", () => {
  const tracker = new ValueTracker(0);
  const anim = new A.ChangeValue(tracker, 5, { timeSpan: [1, 1] });
  anim.begin();
  anim.interpolate(0.5);
  assert.ok(Number.isFinite(tracker.getValue()));
  anim.interpolate(1.0);
  assert.equal(tracker.getValue(), 5);
});

test("VMobject constructor accepts multi-element and singleton array strokeWidth", () => {
  const line = new S.Line([-2, 0], [2, 0], { strokeWidth: [8, 5, 2] });
  assert.deepEqual(line.strokeProfile, [8, 5, 2]);
  assert.equal(line.strokeWidth, 8);
  const items = drawItems(line);
  assert.ok(items.length >= 1);
  assert.ok(items.every((i) => Number.isFinite(i.strokeWidth) && i.strokeWidth > 0));

  const single = new S.Line([0, 0], [1, 0], { strokeWidth: [3] });
  assert.equal(single.strokeProfile, null);
  assert.equal(single.strokeWidth, 3);
  const sItems = drawItems(single);
  assert.equal(sItems.length, 1);
  assert.ok(Number.isFinite(sItems[0].strokeWidth) && sItems[0].strokeWidth > 0);
});

test("path cache invalidates immediately on interior in-place point mutation", () => {
  const sq = new S.Square();
  const before = drawItems(sq)[0].d;
  sq.points[1][1] += 1;
  const after = drawItems(sq)[0].d;
  assert.notEqual(after, before);
  assert.equal(after, pathData(sq.points));
});

test("setStrokeOpacity changes stroke without filling open curves", () => {
  const arc = new S.Line([-2, 0], [2, 0], { pathArc: 1.2 });
  assert.equal(arc.getFillOpacity(), 0);
  arc.setStrokeOpacity(0.15);
  assert.equal(arc.getStrokeOpacity(), 0.15);
  assert.equal(arc.getFillOpacity(), 0);
});

test("DashedLine preserves public geometry API and dash gaps in both modes", () => {
  for (const singlePath of [false, true]) {
    const dl = new S.DashedLine([0, 0], [4, 0], { dashLength: 1, singlePath });
    assert.deepEqual(dl.getStart(), [0, 0]);
    assert.deepEqual(dl.getEnd(), [4, 0]);
    assert.deepEqual(dl.getVector(), [4, 0]);
    // Visible dash length excludes gaps (< 4, ~2.667).
    const len = dl.getArcLength();
    assert.ok(len > 2.0 && len < 3.2, `singlePath=${singlePath}: got arc length ${len}`);
  }
  const flatDl = new S.DashedLine([-4, 0], [4, 0], { dashLength: 0.2, singlePath: true });
  assert.equal(flatDl.submobjects.length, 0);
  assert.equal(drawItems(flatDl).length, 1);
});

test("single-curve Line with [0, 5, 0] tapered stroke still draws non-zero stroke", () => {
  const tapered = new S.Line([0, 0], [2, 0], { strokeWidth: [0, 5, 0] });
  const items = drawItems(tapered);
  assert.equal(items.length, 1);
  assert.ok(items[0].strokeWidth > 0);
});

test("flattenVMobjects preserves z-order, translucency, and never duplicates children", async () => {
  // Consecutive same-color dots merge into 1 path.
  const dots = new VGroup(...Array.from({ length: 20 }, (_, i) => new S.Dot({ point: [i * 0.1, 0], fillColor: COLORS.BLUE })));
  const flat = flattenVMobjects(dots);
  assert.equal(flat.submobjects.length, 1);

  // Nested descendant under a non-mergeable translucent parent must NOT be duplicated.
  const parent = new S.Dot({ fillOpacity: 0.5 });
  parent.add(new S.Dot({ point: [1, 0] }));
  assert.equal(parent.familyMembersWithPoints().length, 2);
  assert.equal(flattenVMobjects(parent).familyMembersWithPoints().length, 2);

  // Interleaved blue -> red -> blue must preserve 3 layers, not reorder red to top.
  const interleaved = new VGroup(
    new S.Dot({ point: [0, 0], fillColor: COLORS.BLUE }),
    new S.Dot({ point: [0, 0], fillColor: COLORS.RED }),
    new S.Dot({ point: [0, 0], fillColor: COLORS.BLUE }),
  );
  const ordered = flattenVMobjects(interleaved);
  assert.equal(ordered.submobjects.length, 3);
  assert.deepEqual(
    ordered.submobjects.map((m) => m.getFillColor()),
    [COLORS.BLUE, COLORS.RED, COLORS.BLUE],
  );

  // Translucent shapes stay separate by default.
  const translucent = new VGroup(
    new S.Dot({ point: [0, 0], fillColor: COLORS.BLUE, fillOpacity: 0.4 }),
    new S.Dot({ point: [0.05, 0], fillColor: COLORS.BLUE, fillOpacity: 0.4 }),
  );
  assert.equal(flattenVMobjects(translucent).submobjects.length, 2);
  assert.equal(flattenVMobjects(translucent, { mergeTranslucent: true }).submobjects.length, 1);

  // Tex flatten reduces glyph count while keeping colors in order.
  const eq = await Tex.create("abc = def", { t2c: { a: COLORS.BLUE }, flatten: true });
  assert.ok(eq.submobjects.length <= 3);
});

test("ImageMobject supports grouped FadeIn, rotation matrix, and circular clip", () => {
  const img = new S.ImageMobject("assets/logo.png", { width: 4, height: 2, clipCircle: true });
  img.rotate(PI / 2);
  const scene = new Scene().add(img);
  const svg = renderSvg(scene);
  assert.match(svg, /<image [^>]*href="assets\/logo\.png"/);
  assert.match(svg, /clip-path="circle\(50% at 50% 50%\)"/);
  // Width/height stay 4x2 while the affine matrix carries the 90-degree rotation.
  assert.match(svg, /width="4" height="2"/);
  assert.match(svg, /transform="matrix\(0,1,1,0,/);

  // Grouped FadeIn inside VGroup and Group must interpolate image opacity.
  for (const Wrap of [VGroup, Group]) {
    const child = new S.ImageMobject("logo.png");
    const group = new Wrap(child);
    const fade = new A.FadeIn(group);
    fade.begin();
    assert.equal(child.getOpacity(), 0);
    fade.interpolate(0.5);
    assert.ok(child.getOpacity() > 0.1 && child.getOpacity() < 0.9, `expected mid opacity, got ${child.getOpacity()}`);
    fade.finish();
    assert.equal(child.getOpacity(), 1);
  }
});

test("StepScene.logicalTime tracks nominal scene time across sub-frame plays", async () => {
  let midX = null;
  const renderer = {
    render(scene) {
      if (midX === null && scene.logicalTime >= 0.3 - 1e-6) {
        midX = scene.mobjects[0]?.getCenter()[0];
      }
    },
  };
  await runScene(async (s) => {
    const dot = new S.Dot({ point: [0, 0] });
    s.add(dot);
    for (let k = 0; k < 10; k++) {
      await s.play(dot.animate.shift([1, 0]), { runTime: 0.06, rateFunc: (t) => t });
    }
  }, { target: 0, animate: true, clock: fixedClock(20), renderer });
  // 5 of 10 shifts = x ≈ 5 at logicalTime 0.30s (not 3 from rounded clock time).
  assert.ok(midX !== null && Math.abs(midX - 5) < 0.2, `expected x≈5 at 50% logical time, got ${midX}`);
});

test("ValueTracker with shorter runTime clamps during simultaneous longer play", async () => {
  const tracker = new ValueTracker(0);
  const vals = [];
  const renderer = { render: () => vals.push(tracker.getValue()) };
  await runScene(async (s) => {
    const sq = new S.Square();
    s.add(tracker);
    await s.play(
      new A.ChangeValue(tracker, 1, { runTime: 0.8 }),
      new A.FadeIn(sq, { timeSpan: [0.2, 1.6] }),
    );
  }, { target: 0, animate: true, clock: fixedClock(20), renderer });
  assert.ok(vals.every((v) => v >= -1e-6 && v <= 1 + 1e-6), `tracker overshot: ${Math.max(...vals)}`);
});
