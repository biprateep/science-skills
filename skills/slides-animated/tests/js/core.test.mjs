// Tests the numerical core against outputs recorded from manim itself.
//
//     node --test skills/slides-animated/tests/js/
//
// manim stores points as float32, so point comparisons allow a relative
// error of 2e-6 (about 16 float32 ulps) plus 1e-6 absolute.

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import * as core from "../../assets/motion/core.js";
import { svgPathToPoints } from "../../assets/motion/svgpath.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const F = JSON.parse(fs.readFileSync(path.join(here, "../fixtures/manim_reference.json"), "utf8"));

function maxDeviation(actual, expected) {
  if (typeof expected === "number") {
    return Math.abs(actual - expected) / (1 + Math.abs(expected));
  }
  assert.equal(actual.length, expected.length, `length ${actual.length} != ${expected.length}`);
  return Math.max(0, ...expected.map((e, i) => maxDeviation(actual[i], e)));
}

function close(actual, expected, tolerance, label) {
  const deviation = maxDeviation(actual, expected);
  assert.ok(deviation <= tolerance, `${label}: max relative deviation ${deviation.toExponential(2)} > ${tolerance}`);
  return deviation;
}

const POINTS = 2e-6;
const EXACT = 1e-12;

test("rate functions match manim", () => {
  const funcs = {
    ...core.RATE_FUNCTIONS,
    not_quite_there: core.notQuiteThere(),
    "squish_smooth_0.2_0.6": core.squishRateFunc(core.smooth, 0.2, 0.6),
  };
  for (const [name, values] of Object.entries(F.rate_functions.values)) {
    assert.ok(funcs[name], `missing rate function ${name}`);
    close(F.rate_functions.t.map(funcs[name]), values, 1e-12, name);
  }
});

test("sub-alphas (lagged parts) match manim", () => {
  for (const c of F.sub_alphas.cases) {
    const actual = F.sub_alphas.t.map((a) =>
      Array.from({ length: c.n }, (_, i) => core.getSubAlpha(a, i, c.n, c.lag_ratio, core.smooth)));
    close(actual, c.values, EXACT, `lag ${c.lag_ratio} n ${c.n}`);
  }
});

test("group timings match manim", () => {
  for (const c of F.group_timings) {
    const lag = c.lag_ratio === "LaggedStart default" ? 0.05 : c.lag_ratio;
    const timings = core.buildTimings(c.run_times, lag);
    close(timings, c.timings, EXACT, `timings ${c.run_times}`);
    close(Math.max(...timings.map((t) => t[1])), c.run_time, EXACT, "run_time");
  }
});

test("integer_interpolate matches manim", () => {
  const rows = F.integer_interpolate;
  rows.forEach(([a, value, residue], k) => {
    const n = k < 21 ? 2 : 5;
    const [v, r] = core.integerInterpolate(0, n, a);
    assert.equal(v, value, `value at ${a}, n ${n}`);
    close(r, residue, 1e-12, `residue at ${a}`);
  });
});

test("Write defaults and per-glyph schedule match manim", () => {
  for (const c of F.write_defaults) {
    const [runTime, lag] = core.writeDefaults(c.n);
    assert.equal(runTime, c.run_time, `run_time for ${c.n}`);
    close(lag, c.lag_ratio, EXACT, `lag for ${c.n}`);
  }
  for (const c of F.write_schedule.cases) {
    // A VGroup of n squares: n + 1 family members, the group itself first.
    assert.equal(c.family_size, c.n + 1);
    const actual = F.write_schedule.t.map((a) =>
      c.glyph_family_index.map((i) =>
        core.integerInterpolate(0, 2, core.getSubAlpha(a, i, c.family_size, c.lag_ratio, core.linear))));
    const expected = c.schedule.map((row) => row.map(([phase, sub]) => [phase, sub]));
    close(actual, expected, EXACT, `schedule n ${c.n}`);
  }
});

test("cubic-to-quadratic approximation matches manim", () => {
  for (const c of F.cubic_approximations) {
    close(core.quadraticApproximationOfCubic(...c.cubic), c.quadratics, POINTS, `cubic ${c.cubic}`);
  }
});

test("insert_n_curves matches manim, including ties", () => {
  const sources = {
    circle: core.quadraticBezierPointsForArc(core.TAU, 16),
    line: [[-1, 0], [0, 0], [1, 0]],
  };
  for (const c of F.insert_curves) {
    close(core.insertNCurvesToPointList(c.n, sources[c.source]), c.points, POINTS, `${c.source} n ${c.n}`);
  }
});

test("align_points matches manim", () => {
  for (const c of F.alignments) {
    const [a, b] = core.alignPointLists(c.source, c.target);
    close(a, c.aligned_source, POINTS, `${c.name} source`);
    close(b, c.aligned_target, POINTS, `${c.name} target`);
  }
});

test("pointwise_become_partial matches manim", () => {
  const shapes = { circle: core.quadraticBezierPointsForArc(core.TAU, 16), square: F.shapes.square };
  for (const c of F.partials) {
    const source = shapes[c.shape || "circle"];
    close(core.partialPoints(source, c.a, c.b), c.points, POINTS, `${c.shape || "circle"} [${c.a}, ${c.b}]`);
  }
});

test("path_along_arc matches manim", () => {
  for (const c of F.arcs) {
    const f = core.pathAlongArc(c.angle);
    const actual = c.alphas.map((a) => f(c.start, c.end, a));
    close(actual, c.points, POINTS, `arc ${c.angle}`);
  }
});

test("SVG path parsing matches manim", () => {
  for (const [name, c] of Object.entries(F.svg_paths)) {
    close(svgPathToPoints(c.d), c.points, POINTS, name);
  }
});

test("matching blocks match manim's grouping", () => {
  for (const c of F.matching_blocks) {
    assert.deepEqual(core.matchingBlocks(c.source, c.target), c.blocks, `${c.source.join("")}`);
  }
});

test("colour interpolation is linear in sRGB, as manim's", () => {
  const rgb = core.colorToRgb(core.interpolateColor("#FC6255", "#58C4DD", 0.5));
  close(rgb, F.interpolation.half_stroke_rgba.slice(0, 3), 4e-3, "RED to BLUE at 0.5");
});
