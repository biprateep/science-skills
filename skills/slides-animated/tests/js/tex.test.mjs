// Tests Tex against glyph boxes measured from manim's own Tex (basic
// template, tests/fixtures/manim_tex.json): sizes, positions, glyph counts.

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import * as A from "../../assets/motion/animation.js";
import { COLORS } from "../../assets/motion/core.js";
import { DecimalNumber, Tex, setTexConverter } from "../../assets/motion/tex.js";
import { nodeConverter } from "./mathjax-node.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const MANIM = JSON.parse(fs.readFileSync(path.join(here, "../fixtures/manim_tex.json"), "utf8"));
setTexConverter(nodeConverter());

test("a 0 is font_size / 144 units tall, centred, as in manim", async () => {
  const zero = await Tex.create("0");
  assert.ok(Math.abs(zero.getHeight() - MANIM["0"].h) < 1e-9);
  assert.ok(Math.hypot(...zero.getCenter()) < 1e-9);
  const big = await Tex.create("0", { fontSize: 96 });
  assert.ok(Math.abs(big.getHeight() - 2 * MANIM["0"].h) < 1e-6);
});

test("formulas match manim's glyph count, size and glyph positions", async () => {
  for (const [latex, ref] of Object.entries(MANIM)) {
    const tex = await Tex.create(latex);
    assert.equal(tex.glyphs().length, ref.n, `${latex}: glyph count`);
    // New Computer Modern versus Computer Modern, and MathJax's spacing
    // versus TeX's: a few hundredths of a unit.
    assert.ok(Math.abs(tex.getWidth() - ref.w) < 0.06, `${latex}: width ${tex.getWidth()} vs ${ref.w}`);
    assert.ok(Math.abs(tex.getHeight() - ref.h) < 0.06, `${latex}: height ${tex.getHeight()} vs ${ref.h}`);
    tex.glyphs().forEach((g, i) => {
      const [x, y, w, h] = ref.glyphs[i];
      const [cx, cy] = g.getCenter();
      assert.ok(Math.hypot(cx - x, cy - y) < 0.06, `${latex}: glyph ${i} at ${cx},${cy} vs ${x},${y}`);
      assert.ok(Math.abs(g.getWidth() - w) < 0.03 && Math.abs(g.getHeight() - h) < 0.03, `${latex}: glyph ${i} size`);
    });
  }
});

test("parts are selected by their TeX or a \\class tag", async () => {
  const tex = await Tex.create(String.raw`\class{lhs}{e^{i\pi}} + 1 = 0`, { t2c: { "\\pi": COLORS.YELLOW } });
  assert.equal(tex.get("lhs").submobjects.length, 3);
  assert.equal(tex.get("e^{i\\pi}").submobjects.length, 3);
  assert.equal(tex.get("\\pi").at(0).getFillColor(), COLORS.YELLOW);
  assert.equal(tex.get("e").at(0).getFillColor(), COLORS.WHITE);
});

test("TransformMatchingTex pairs glyphs by symbol", async () => {
  const a = await Tex.create("a + b = c");
  const b = await Tex.create("a = c - b");
  const anim = new A.TransformMatchingTex(a, b);
  const moved = anim.animations.filter((x) => x.constructor.name === "Transform").length;
  assert.ok(moved >= 3, `${moved} matched runs`);
});

test("DecimalNumber redraws in place", async () => {
  await Tex.create("0123456789.-");
  const d = new DecimalNumber(3.14159).shift([2, 1]);
  assert.equal(d.glyphs ? d.glyphs().length : d.submobjects.length, 4);
  const center = d.getCenter();
  d.setValue(-12.5);
  assert.equal(d.submobjects.length, 6);
  assert.ok(Math.hypot(d.getCenter()[0] - center[0], d.getCenter()[1] - center[1]) < 1e-9);
});
