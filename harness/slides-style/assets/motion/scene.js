// motion/scene.js: manim's Scene bookkeeping, without a window.
//
// The mobject list, add/remove with manim's family semantics, and the
// play lifecycle (begin, add what is new, interpolate, finish, clean up,
// run updaters) from manimlib/scene/scene.py. Drawing and timing live in
// player.js; this module runs under Node for tests.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import { FRAME_HEIGHT, FRAME_WIDTH, clip } from "./core.js";
import { prepareAnimation } from "./animation.js";
import { Mobject } from "./mobject.js";

/** The camera: a rectangle the size of the visible frame. */
export class CameraFrame extends Mobject {
  constructor() {
    super();
    const w = FRAME_WIDTH / 2;
    const h = FRAME_HEIGHT / 2;
    this.points = [[-w, -h], [w, -h], [w, h], [-w, h]];
    this.isCameraFrame = true;
  }

  /** [x, y, width, height] of the visible region, y up. */
  getRegion() {
    const [dl, , ur] = this.getBoundingBox();
    return [dl[0], dl[1], ur[0] - dl[0], ur[1] - dl[1]];
  }
}

/** A number that animations tween; dependents read it in updaters. */
export class ValueTracker extends Mobject {
  constructor(value = 0) {
    super();
    this.value = value;
  }

  getValue() {
    return this.value;
  }

  setValue(value) {
    this.value = value;
    return this;
  }

  incrementValue(delta) {
    return this.setValue(this.value + delta);
  }

  copyStyleInto(clone) {
    clone.value = this.value;
  }

  interpolate(m1, m2, alpha) {
    this.value = m1.value + (m2.value - m1.value) * alpha;
    return this;
  }
}

function recursiveRemove(mobjects, toRemove) {
  const result = [];
  let found = false;
  for (const m of mobjects) {
    if (toRemove.has(m)) {
      found = true;
    } else if (m.getFamily().some((f) => toRemove.has(f))) {
      found = true;
      result.push(...recursiveRemove(m.submobjects, toRemove)[0]);
    } else {
      result.push(m);
    }
  }
  return [result, found];
}

export class Scene {
  constructor() {
    this.mobjects = [];
    this.time = 0;
    this.frame = new CameraFrame();
    this.updaters = [];
  }

  add(...mobjects) {
    this.remove(...mobjects);
    this.mobjects.push(...mobjects);
    return this;
  }

  remove(...mobjects) {
    const toRemove = new Set(mobjects.flatMap((m) => m.getFamily()));
    this.mobjects = recursiveRemove(this.mobjects, toRemove)[0];
    return this;
  }

  clear() {
    this.mobjects = [];
    return this;
  }

  bringToFront(...mobjects) {
    return this.add(...mobjects);
  }

  bringToBack(...mobjects) {
    this.remove(...mobjects);
    this.mobjects.unshift(...mobjects);
    return this;
  }

  getMobjectFamilyMembers() {
    return this.mobjects.flatMap((m) => m.getFamily());
  }

  addUpdater(fn) {
    this.updaters.push(fn);
    return this;
  }

  updateMobjects(dt) {
    for (const m of this.mobjects) m.update(dt);
    this.frame.update(dt);
    for (const u of this.updaters) u(dt);
  }

  /** Prepares a play call: animations, with play-level overrides applied. */
  prepare(protoAnimations, { runTime = null, rateFunc = null, lagRatio = null } = {}) {
    const animations = protoAnimations.map(prepareAnimation);
    for (const anim of animations) anim.updateRateInfo(runTime, rateFunc, lagRatio);
    return animations;
  }

  beginAnimations(animations) {
    let onScreen = new Set(this.getMobjectFamilyMembers());
    for (const anim of animations) {
      anim.begin();
      if (anim.mobject === this.frame || anim.mobject.isCameraFrame) continue;
      const family = anim.mobject.getFamily();
      const drawn = family.filter((m) => m.hasPoints());
      const shownAlready = drawn.length > 0 && drawn.every((m) => onScreen.has(m));
      if (!onScreen.has(anim.mobject) && !shownAlready) {
        this.add(anim.mobject);
        onScreen = new Set([...onScreen, ...family]);
      }
    }
  }

  /** Advances every animation to time t (seconds since the play began). */
  interpolateAnimations(animations, t, dt = 0) {
    for (const anim of animations) {
      const alpha = anim.runTime > 0 ? clip(t / anim.runTime, 0, 1) : 1;
      anim.interpolate(alpha);
    }
    this.updateMobjects(dt);
  }

  finishAnimations(animations) {
    for (const anim of animations) {
      anim.finish();
      anim.cleanUpFromScene(this);
    }
    this.updateMobjects(0);
  }

  /** Runs a play call to its end at once, as manim does when skipping. */
  playInstantly(...protoAnimations) {
    const options = isOptions(protoAnimations[protoAnimations.length - 1]) ? protoAnimations.pop() : {};
    const animations = this.prepare(protoAnimations, options);
    this.beginAnimations(animations);
    const runTime = Math.max(...animations.map((a) => a.getRunTime()));
    this.interpolateAnimations(animations, runTime, 0);
    this.finishAnimations(animations);
    this.time += runTime;
    return animations;
  }
}

export function isOptions(value) {
  return value && typeof value === "object" && !(value instanceof Mobject) &&
    typeof value.build !== "function" && typeof value.begin !== "function" && !Array.isArray(value);
}
