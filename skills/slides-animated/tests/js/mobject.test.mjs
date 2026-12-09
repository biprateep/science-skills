// Tests shapes and mobject behaviour against outputs recorded from manim.

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import * as core from "../../assets/motion/core.js";
import { VGroup } from "../../assets/motion/mobject.js";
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

const POINTS = 2e-6;

test("shapes have manim's control points", () => {
  const built = {
    circle: new shapes.Circle(),
    circle_r2: new shapes.Circle({ radius: 2 }),
    square: new shapes.Square(),
    square_s3: new shapes.Square({ sideLength: 3 }),
    rectangle_4x2: new shapes.Rectangle({ width: 4, height: 2 }),
    line: new shapes.Line(core.LEFT, core.RIGHT),
    line_diag: new shapes.Line(core.ORIGIN, [2, 1]),
    arc_quarter: new shapes.Arc({ startAngle: 0, angle: Math.PI / 2 }),
    arc_neg: new shapes.Arc({ startAngle: Math.PI / 4, angle: (-3 * Math.PI) / 4, radius: 1.5 }),
    triangle: new shapes.Polygon([[0, 0], [1, 0], [0, 1]]),
    hexagon: new shapes.RegularPolygon({ n: 6 }),
    dot: new shapes.Dot(),
    arrow: new shapes.Arrow(core.LEFT, core.RIGHT),
    arrow_long: new shapes.Arrow([-2, 0], [2, 1]),
    annulus: new shapes.Annulus(),
  };
  for (const [name, mob] of Object.entries(built)) {
    close(mob.points, F.shapes[name], POINTS, name);
  }
  close(new shapes.Dot().getWidth(), F.shapes.dot_width, 1e-9, "dot width");
  close(new shapes.SurroundingRectangle(new shapes.Square()).getWidth(), F.shapes.surrounding_square_buff, 1e-9, "surrounding rectangle");
});

test("shape defaults match manim's colours and strokes", () => {
  const circle = new shapes.Circle();
  assert.equal(circle.getStrokeColor(), core.COLORS.RED);
  assert.equal(circle.getStrokeWidth(), 4);
  assert.equal(circle.getFillOpacity(), 0);
  const dot = new shapes.Dot();
  assert.equal(dot.getFillColor(), core.COLORS.WHITE);
  assert.equal(dot.getFillOpacity(), 1);
  assert.equal(dot.getStrokeWidth(), 0);
  const rect = new shapes.SurroundingRectangle(new shapes.Square());
  assert.equal(rect.getStrokeColor(), core.COLORS.YELLOW);
});

test("family alignment pads like manim, with invisible copies", () => {
  for (const c of F.family_alignment) {
    const g1 = new VGroup(...Array.from({ length: c.n1 }, (_, i) => new shapes.Square().shift([i, 0])));
    const g2 = new VGroup(...Array.from({ length: c.n2 }, (_, i) => new shapes.Circle().shift([0, i])));
    const before = [...g1.submobjects];
    g1.alignFamily(g2);
    assert.equal(g1.submobjects.length, c.length, `${c.n1} -> ${c.n2}`);
    const originals = g1.submobjects.map((m) => (before.includes(m) ? before.indexOf(m) : null));
    assert.deepEqual(originals, c.originals, `${c.n1} -> ${c.n2} originals`);
    const invisible = g1.submobjects.map((m) => m.getStrokeOpacity() === 0 && m.getFillOpacity() === 0);
    assert.deepEqual(invisible, c.invisible_copy, `${c.n1} -> ${c.n2} invisible`);
  }
});

test("a Circle-to-Square blend at one half matches manim", () => {
  const a = new shapes.Circle({ strokeColor: "#FC6255", strokeWidth: 4 });
  const b = new shapes.Square({ strokeColor: "#58C4DD", strokeWidth: 8 }).shift([2, 0]);
  a.alignPoints(b);
  const m = a.copy().interpolate(a, b, 0.5);
  close(m.points, F.interpolation.half_points, POINTS, "points");
  close([...m.strokeRgb, m.strokeOpacity], F.interpolation.half_stroke_rgba, 4e-3, "stroke rgba");
  close(m.strokeWidth, F.interpolation.half_stroke_width, 1e-9, "stroke width");
});

test("geometry helpers follow manim's conventions", () => {
  const sq = new shapes.Square();
  sq.nextTo(new shapes.Circle(), core.RIGHT);
  close(sq.getLeft()[0], 1.25, 1e-12, "next_to default buff 0.25");
  sq.toEdge(core.UP);
  close(sq.getTop()[1], 3.5, 1e-12, "to_edge buff 0.5");
  const g = new VGroup(new shapes.Square(), new shapes.Square(), new shapes.Square()).arrange(core.RIGHT, { buff: 0.5 });
  close(g.getCenter(), [0, 0], 1e-12, "arrange centres");
  close(g.getWidth(), 7, 1e-12, "arrange spacing");
  const c = new shapes.Circle().scale(2, { aboutEdge: core.LEFT });
  close(c.getLeft()[0], -1, 1e-12, "scale about edge");
});
