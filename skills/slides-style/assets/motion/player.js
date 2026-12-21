// motion/player.js: runs a scene's construct function step by step.
//
// A slide's scene is an async function of a StepScene:
//
//   async function euler(s) {
//     const eq = await Tex.create(String.raw`e^{i\pi} + 1 = 0`);
//     await s.play(new Write(eq));          // step 0 plays on entering the slide
//     await s.next();                       // the presenter advances
//     await s.play(new Indicate(eq.get("\\pi")));
//   }
//
// Showing step k means running the function again from the start: every
// play() and wait() before step k completes at once, as manim does when it
// skips animations, the plays of step k run in real time, and the next()
// that would begin step k + 1 stops the run. Going back, jumping, and
// reloading therefore always land on exactly the state the plays produce.

import { Scene, isOptions } from "./scene.js";

export class StepAbort extends Error {
  constructor() {
    super("step boundary");
  }
}

/** Real time: requestAnimationFrame in a page, timers elsewhere. */
export const realClock = {
  now: () => performance.now() / 1000,
  frame: () => new Promise((resolve) => {
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(() => resolve());
    else setTimeout(resolve, 1000 / 60);
  }),
};

/** A clock that advances a fixed step per frame, for frame-exact renders. */
export function fixedClock(fps = 60) {
  let n = 0;
  return { now: () => n / fps, frame: async () => { n += 1; } };
}

export class StepScene extends Scene {
  /**
   * @param {object} options
   * @param {number} options.target the step to show (Infinity: all of them)
   * @param {boolean} options.animate play the target step in real time
   * @param {object} options.renderer has render(scene); null to draw nothing
   * @param {object} options.clock {now(), frame()}; realClock by default
   * @param {number} options.speed playback speed multiplier
   * @param {object} options.token cancelled when another run takes over
   */
  constructor({ target = Infinity, animate = false, renderer = null, clock = realClock, speed = 1, token = {} } = {}) {
    super();
    Object.assign(this, { target, animate, renderer, clock, speed, token });
    this.step = 0;
    this.playTime = 0;
  }

  get logicalTime() {
    return this.time + this.playTime;
  }

  get live() {
    return this.animate && this.step === this.target;
  }

  checkCancelled() {
    if (this.token.cancelled) throw new StepAbort();
  }

  draw() {
    if (this.renderer) this.renderer.render(this);
  }

  /** Runs `onTime(t)` each frame for `duration` seconds of scene time. */
  async runFor(duration, onTime) {
    const start = this.clock.now();
    let last = 0;
    for (;;) {
      await this.clock.frame();
      this.checkCancelled();
      const t = Math.min((this.clock.now() - start) * this.speed, duration);
      this.playTime = t;
      onTime(t, t - last);
      last = t;
      this.draw();
      if (t >= duration) return;
    }
  }

  async play(...protoAnimations) {
    this.checkCancelled();
    if (!this.live) {
      this.playInstantly(...protoAnimations);
      return;
    }
    const options = isOptions(protoAnimations[protoAnimations.length - 1]) ? protoAnimations.pop() : {};
    const animations = this.prepare(protoAnimations, options);
    this.beginAnimations(animations);
    const runTime = Math.max(...animations.map((a) => a.getRunTime()));
    await this.runFor(runTime, (t, dt) => this.interpolateAnimations(animations, t, dt));
    this.finishAnimations(animations);
    this.playTime = 0;
    this.time += runTime;
    this.draw();
  }

  async wait(duration = 1) {
    this.checkCancelled();
    if (!this.live) {
      // Time-based updaters still see every frame, as when manim skips.
      const dt = 1 / 30;
      for (let t = 0; t < duration - 1e-9; t += dt) this.updateMobjects(Math.min(dt, duration - t));
      this.time += duration;
      return;
    }
    await this.runFor(duration, (t, dt) => this.updateMobjects(dt));
    this.playTime = 0;
    this.time += duration;
  }

  /** The boundary between steps: the presenter's click. */
  async next() {
    this.checkCancelled();
    if (this.step >= this.target) throw new StepAbort();
    this.step += 1;
  }
}

/**
 * Runs a construct function up to `target` and returns the scene.
 * Resolves when the target step has finished (or the run was cancelled).
 */
export async function runScene(construct, options = {}) {
  const scene = new StepScene(options);
  try {
    await construct(scene);
  } catch (error) {
    if (!(error instanceof StepAbort)) throw error;
  }
  if (!scene.token.cancelled) scene.draw();
  return scene;
}

/** How many steps a construct function has: one more than its next() calls. */
export async function countSteps(construct) {
  const scene = await runScene(construct, { target: Infinity, animate: false });
  return scene.step + 1;
}

/** manim's always_redraw: a mobject rebuilt by `fn` on every frame. */
export function alwaysRedraw(fn) {
  const mob = fn();
  mob.addUpdater((m) => m.become(fn()));
  return mob;
}
