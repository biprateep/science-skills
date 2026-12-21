// Tests step playback: rebuilding to any step reproduces the state that
// playing through produces, steps are counted from next() calls, real-time
// plays follow the clock, and cancelled runs stop.

import assert from "node:assert/strict";
import test from "node:test";

import * as A from "../../assets/motion/animation.js";
import { COLORS } from "../../assets/motion/core.js";
import { countSteps, fixedClock, runScene } from "../../assets/motion/player.js";
import { ValueTracker } from "../../assets/motion/scene.js";
import * as S from "../../assets/motion/shapes.js";
import { setTheme } from "../../assets/motion/theme.js";

async function construct(s) {
  const sq = new S.Square();
  await s.play(new A.ShowCreation(sq));
  await s.next();
  await s.play(sq.animate.shift([2, 0]));
  await s.wait(0.5);
  await s.next();
  const c = new S.Circle();
  await s.play(new A.ReplacementTransform(sq, c));
  s.result = c;
}

test("steps are one more than next() calls", async () => {
  assert.equal(await countSteps(construct), 3);
});

test("rebuilding instantly equals playing through in real time", async () => {
  for (const target of [0, 1, 2]) {
    const quick = await runScene(construct, { target, animate: false });
    const played = await runScene(construct, { target, animate: true, clock: fixedClock(30) });
    const shape = (scene) => scene.mobjects.map((m) => [m.constructor.name, m.getCenter().map((v) => +v.toFixed(9))]);
    assert.deepEqual(shape(played), shape(quick), `step ${target}`);
  }
});

test("a live play advances with the clock and ends exactly at run time", async () => {
  const frames = [];
  const renderer = { render: (scene) => frames.push(scene.mobjects[0]?.getCenter()[0]) };
  await runScene(async (s) => {
    const sq = new S.Square();
    s.add(sq);
    await s.play(sq.animate.shift([1, 0]), { runTime: 1 });
  }, { target: 0, animate: true, clock: fixedClock(10), renderer });
  assert.ok(frames.length === 12, `${frames.length} frames`);
  assert.equal(frames.at(-1), 1);
  assert.ok(frames.slice(0, 10).every((x, i, a) => i === 0 || x >= a[i - 1]));
});

test("time-based updaters see the same time either way", async () => {
  const spin = async (s) => {
    const t = new ValueTracker(0);
    t.addUpdater((m, dt) => m.incrementValue(dt));
    s.add(t);
    await s.wait(2);
    s.tracker = t;
  };
  const quick = await runScene(spin, { target: 0 });
  const live = await runScene(spin, { target: 0, animate: true, clock: fixedClock(30) });
  assert.ok(Math.abs(quick.tracker.getValue() - 2) < 1e-9);
  assert.ok(Math.abs(live.tracker.getValue() - 2) < 1e-9);
});

test("a cancelled run stops at its next frame", async () => {
  const token = {};
  let frames = 0;
  const renderer = { render: () => { frames += 1; if (frames === 3) token.cancelled = true; } };
  await runScene(construct, { target: 0, animate: true, clock: fixedClock(30), renderer, token });
  assert.equal(frames, 3);
});

test("the light theme re-inks manim's names before scenes are built", () => {
  setTheme("light");
  try {
    assert.equal(new S.Circle().getStrokeColor(), "#D62728");
    assert.equal(COLORS.WHITE, "#000000");
    assert.equal(new A.Indicate(new S.Square()).color, "#C00000");
  } finally {
    setTheme("dark");
  }
  assert.equal(new S.Circle().getStrokeColor(), "#FC6255");
});
