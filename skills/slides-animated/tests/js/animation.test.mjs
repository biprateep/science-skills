// Tests animations against outputs recorded from manim, and the scene's
// add/remove bookkeeping against manim's semantics.

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import * as A from "../../assets/motion/animation.js";
import * as core from "../../assets/motion/core.js";
import { VGroup, VMobject } from "../../assets/motion/mobject.js";
import { Scene, ValueTracker } from "../../assets/motion/scene.js";
import * as shapes from "../../assets/motion/shapes.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const F = JSON.parse(fs.readFileSync(path.join(here, "../fixtures/manim_reference.json"), "utf8"));

function maxDeviation(actual, expected) {
  if (typeof expected === "number") return Math.abs(actual - expected) / (1 + Math.abs(expected));
  assert.equal(actual.length, expected.length, `length ${actual.length} != ${expected.length}`);
  return Math.max(0, ...expected.map((e, i) => maxDeviation(actual[i], e)));
}

function close(actual, expected, tolerance, label) {
  const d = maxDeviation(actual, expected);
  assert.ok(d <= tolerance, `${label}: max relative deviation ${d.toExponential(2)} > ${tolerance}`);
}

test("Write traces then fills each glyph exactly as manim's Write", () => {
  for (const c of F.write_schedule.cases) {
    const group = new VGroup(...Array.from({ length: c.n }, () => new shapes.Square().setFill(null, 1)));
    const w = new A.Write(group);
    w.begin();
    assert.equal(w.families.length, c.family_size);
    close(w.lagRatio, c.lag_ratio, 1e-12, "lag ratio");
    F.write_schedule.t.forEach((a, k) => {
      w.interpolate(a);
      const glyphs = c.glyph_family_index.map((i) => w.families[i][0]);
      const actual = glyphs.map((g) => [g.getFillOpacity(), g.getStrokeWidth()]);
      const expected = c.schedule[k].map((row) => [row[2], row[3]]);
      close(actual, expected, 1e-6, `n ${c.n} at t ${a}`);
    });
  }
});

test("Indicate scales by 1.2 and turns yellow", () => {
  const ind = new A.Indicate(new shapes.Square());
  const target = ind.createTarget();
  close(target.getWidth(), F.interpolation.indicate_target_width, 1e-9, "width");
  assert.equal(target.getFillColor(), F.interpolation.indicate_target_color);
  assert.equal(ind.rateFunc, core.thereAndBack);
});

test("passing flashes use manim's bounds and Gaussian profile", () => {
  const flash = new A.ShowPassingFlash(new shapes.Line(), { timeWidth: 0.1 });
  close(F.flashes.t.map((a) => flash.getBounds(a)), F.flashes.passing_bounds, 1e-12, "bounds");
  const path11 = new VMobject({ strokeWidth: 4 });
  path11.points = Array.from({ length: 11 }, (_, i) => [i / 10, 0]);
  const v = new A.VShowPassingFlash(path11, { timeWidth: 0.3, taperWidth: 0.05 });
  close(Array.from({ length: 11 }, (_, i) => v.taperKernel(i / 10)), F.flashes.vflash_taper, 1e-12, "taper");
  v.begin();
  [0, 0.3, 0.5, 1].forEach((alpha, k) => {
    v.interpolateSubmobject(path11, path11, alpha);
    close(path11.strokeProfile, F.flashes.vflash_widths[k], 1e-9, `widths at ${alpha}`);
  });
});

test("scene bookkeeping follows manim's add, remove and play", () => {
  const scene = new Scene();
  const a = new shapes.Square();
  const b = new shapes.Circle();
  const c = new shapes.Triangle();

  scene.playInstantly(new A.FadeIn(a));
  assert.deepEqual(scene.mobjects, [a], "FadeIn adds");
  assert.equal(a.getStrokeOpacity(), 1, "FadeIn ends opaque");

  scene.playInstantly(new A.ReplacementTransform(a, b));
  assert.deepEqual(scene.mobjects, [b], "ReplacementTransform swaps in the target");

  scene.playInstantly(new A.TransformFromCopy(b, c));
  assert.deepEqual(scene.mobjects, [b, c], "TransformFromCopy keeps the source, adds the target");

  scene.playInstantly(new A.FadeOut(b));
  assert.deepEqual(scene.mobjects, [c], "FadeOut removes");
  assert.equal(b.getStrokeOpacity(), 1, "FadeOut restores the mobject's own state");

  const g = new VGroup(new shapes.Square(), new shapes.Circle(), new shapes.Dot());
  scene.add(g);
  scene.remove(g.at(1));
  assert.deepEqual(scene.mobjects, [c, g.at(0), g.at(2)], "removing a member ungroups its siblings");
});

test(".animate builds a MoveToTarget and play overrides run time", () => {
  const scene = new Scene();
  const sq = new shapes.Square();
  scene.add(sq);
  const [anim] = scene.playInstantly(sq.animate.shift([2, 0]).setColor(core.COLORS.BLUE), { runTime: 3 });
  assert.ok(anim instanceof A.MoveToTarget);
  assert.equal(anim.runTime, 3);
  close(sq.getCenter(), [2, 0], 1e-12, "moved");
  assert.equal(sq.getStrokeColor(), core.COLORS.BLUE);
});

test("groups and successions time their parts as manim does", () => {
  const parts = [1, 2, 0.5].map(() => new A.FadeIn(new shapes.Square()));
  parts[1].runTime = 2;
  parts[2].runTime = 0.5;
  const group = new A.AnimationGroup(...parts, { lagRatio: 0.5 });
  close(group.animsWithTimings.map(([, s, e]) => [s, e]), F.group_timings[1].timings, 1e-12, "timings");
  close(group.runTime, F.group_timings[1].run_time, 1e-12, "run time");
  const lagged = new A.LaggedStart(...[1, 2, 3, 4].map(() => new A.FadeIn(new shapes.Square())));
  close(lagged.runTime, F.group_timings[4].run_time, 1e-12, "LaggedStart default lag");
});

test("TransformMatchingParts moves shape matches and fades the rest", () => {
  const scene = new Scene();
  const source = new VGroup(new shapes.Square(), new shapes.Circle().shift([3, 0]));
  const target = new VGroup(new shapes.Circle().shift([-3, 0]), new shapes.Triangle().shift([0, 2]));
  scene.add(source);
  const [anim] = scene.playInstantly(new A.TransformMatchingShapes(source, target));
  const kinds = anim.animations.map((a) => a.constructor.name).sort();
  assert.deepEqual(kinds, ["FadeInFromPoint", "FadeOutToPoint", "Transform"]);
  assert.deepEqual(scene.mobjects, [target], "the target replaces the source");
});

test("number and tracker animations run linearly, as manim's", () => {
  const tracker = new ValueTracker(0);
  const change = new A.ChangeValue(tracker, 10, { rateFunc: core.linear });
  change.begin();
  change.interpolate(0.25);
  close(tracker.getValue(), 2.5, 1e-12, "tracker");
});
