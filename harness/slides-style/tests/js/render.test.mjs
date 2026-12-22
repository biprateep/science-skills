// Tests the SVG renderer's conventions, which tests/reference/compare_frames.py
// checks pixel by pixel against manim.

import assert from "node:assert/strict";
import test from "node:test";

import { COLORS } from "../../assets/motion/core.js";
import { VMobject } from "../../assets/motion/mobject.js";
import { drawItems, pathData, renderSvg } from "../../assets/motion/render.js";
import { Scene } from "../../assets/motion/scene.js";
import * as S from "../../assets/motion/shapes.js";

test("path data closes closed subpaths and splits at breaks", () => {
  const sq = new S.Square();
  assert.match(pathData(sq.points), /^M1 1Q.*Z$/);
  const two = new VMobject();
  two.setPointsAsCorners([[0, 0], [1, 0]]);
  two.addSubpath([[2, 0], [2.5, 0], [3, 0]]);
  assert.equal((pathData(two.points).match(/M/g) || []).length, 2);
});

test("stroke width 100 is one unit, independent of camera zoom on screen", () => {
  const [item] = drawItems(new S.Circle().setStroke(null, 100));
  assert.equal(item.strokeWidth, 1);
  const [zoomed] = drawItems(new S.Circle().setStroke(null, 100), 0.5);
  assert.equal(zoomed.strokeWidth, 0.5);
});

test("backstrokes paint behind the fill; profiles split per curve", () => {
  const sq = new S.Square().setFill(COLORS.RED, 1).setBackstroke(COLORS.BLACK, 6);
  const svg = renderSvg(new Scene().add(sq));
  assert.match(svg, /paint-order="stroke fill"/);
  const tapered = new S.Line([-1, 0], [1, 0]);
  tapered.insertNCurves(3);
  tapered.setStroke(null, [0, 4, 4, 0]);
  const items = drawItems(tapered);
  assert.ok(items.length >= 2 && items.every((i) => i.strokeWidth > 0));
});

test("invisible mobjects draw nothing", () => {
  assert.deepEqual(drawItems(new S.Square().setOpacity(0)), []);
});
