// Tests number lines, axes and graphs against manim's own (fixture group
// "coordinates" in tests/fixtures/manim_reference.json).

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  Axes, FunctionGraph, NumberLine, approxSmoothQuadraticBezierHandles,
} from "../../assets/motion/coordinates.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const C = JSON.parse(fs.readFileSync(path.join(here, "../fixtures/manim_reference.json"), "utf8")).coordinates;

function close(actual, expected, label, tol = 1e-6) {
  assert.equal(actual.length, expected.length, `${label}: ${actual.length} points vs ${expected.length}`);
  actual.forEach((p, i) => {
    const d = Math.hypot(p[0] - expected[i][0], p[1] - expected[i][1]);
    assert.ok(d < tol, `${label}[${i}]: ${p} vs ${expected[i]}`);
  });
}

test("smoothing handles match manim's approximation", () => {
  close(approxSmoothQuadraticBezierHandles([[1, 1], [-1, 1], [-1, -1], [1, -1], [1, 1]]), C.handles_closed, "closed");
  const wave = Array.from({ length: 7 }, (_, i) => [i * 0.5, Math.sin(i * 0.5)]);
  close(approxSmoothQuadraticBezierHandles(wave), C.handles_open, "open");
});

test("FunctionGraph samples and smooths as manim does", () => {
  close(new FunctionGraph(Math.sin, { xRange: [-3, 3, 0.5] }).points, C.sine_graph, "sine");
});

test("NumberLine places its line and ticks as manim does", () => {
  const line = new NumberLine([-3, 3, 1], { bigTickNumbers: [0], unitSize: 1.5 });
  close(line.points, C.number_line.points, "line");
  line.ticks.submobjects.forEach((t, i) => close(t.points, C.number_line.ticks[i], `tick ${i}`));
});

test("Axes map coordinates and graph functions as manim does", () => {
  const axes = new Axes({ xRange: [-2, 5, 1], yRange: [-1, 3, 1], width: 7, height: 4 });
  close(axes.xAxis.points, C.axes.x_axis, "x axis");
  close(axes.yAxis.points, C.axes.y_axis, "y axis");
  close([[0, 0], [1, 2], [-2, -1], [5, 3]].map(([x, y]) => axes.c2p(x, y)), C.axes.c2p, "c2p");
  close(axes.xAxis.ticks.submobjects.map((t) => t.getCenter()), C.axes.x_ticks, "ticks");
  close(axes.getGraph((x) => x ** 2 / 4, { xRange: [-2, 3] }).points, C.axes.graph, "graph");
  const [x, y] = axes.p2c(axes.c2p(1.5, 2.5));
  assert.ok(Math.abs(x - 1.5) < 1e-12 && Math.abs(y - 2.5) < 1e-12);
});
