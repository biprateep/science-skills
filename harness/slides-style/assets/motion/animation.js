// motion/animation.js: manim's animations, with manim's defaults and timing.
//
// Each class follows its manimlib/animation counterpart: an animation
// begins (copies its starting state, aligns with any target), interpolates
// every family member with a lagged, eased sub-alpha, and finishes; the
// scene then adds, removes or replaces mobjects as manim's
// clean_up_from_scene does.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import {
  COLORS, ORIGIN, PI, SMALL_BUFF, TAU, clip, doubleSmooth, getSubAlpha,
  integerInterpolate, lerp, linear, matchingBlocks, mul, pathAlongArc,
  smooth, straightPath, sub, thereAndBack, writeDefaults,
} from "./core.js";
import { Group, Mobject, VGroup, VMobject, zipFamilies } from "./mobject.js";
import { Line, SurroundingRectangle, Underline } from "./shapes.js";

export class Animation {
  constructor(mobject, {
    runTime = 1, timeSpan = null, lagRatio = 0, rateFunc = smooth,
    remover = false, finalAlphaValue = 1, suspendMobjectUpdating = false,
  } = {}) {
    if (!(mobject instanceof Mobject)) throw new TypeError("Animation only works for Mobjects");
    this.mobject = mobject;
    this.runTime = runTime;
    this.timeSpan = timeSpan;
    this.lagRatio = lagRatio;
    this.rateFunc = rateFunc;
    this.remover = remover;
    this.finalAlphaValue = finalAlphaValue;
    this.suspendMobjectUpdating = suspendMobjectUpdating;
  }

  begin() {
    if (this.timeSpan) this.runTime = Math.max(this.timeSpan[1], this.runTime);
    this.startingMobject = this.createStartingMobject();
    this.families = this.getAllFamiliesZipped();
    this.interpolate(0);
  }

  finish() {
    this.interpolate(this.finalAlphaValue);
  }

  cleanUpFromScene(scene) {
    if (this.remover) scene.remove(this.mobject);
  }

  createStartingMobject() {
    return this.mobject.copy();
  }

  getAllMobjects() {
    return [this.mobject, this.startingMobject];
  }

  getAllFamiliesZipped() {
    return zipFamilies(...this.getAllMobjects());
  }

  updateRateInfo(runTime = null, rateFunc = null, lagRatio = null) {
    // manim uses `x or self.x`: zero means "keep".
    this.runTime = runTime || this.runTime;
    this.rateFunc = rateFunc || this.rateFunc;
    this.lagRatio = lagRatio || this.lagRatio;
    return this;
  }

  getRunTime() {
    return this.timeSpan ? Math.max(this.runTime, this.timeSpan[1]) : this.runTime;
  }

  timeSpannedAlpha(alpha) {
    if (!this.timeSpan) return alpha;
    const [start, end] = this.timeSpan;
    if (end <= start) return alpha * this.runTime >= start ? 1 : 0;
    return clip(alpha * this.runTime - start, 0, end - start) / (end - start);
  }

  interpolate(alpha) {
    this.interpolateMobject(alpha);
  }

  interpolateMobject(alpha) {
    const n = this.families.length;
    this.families.forEach((mobs, i) => {
      const subAlpha = this.getSubAlpha(this.timeSpannedAlpha(alpha), i, n);
      this.interpolateSubmobject(...mobs, subAlpha);
    });
  }

  interpolateSubmobject() {}

  getSubAlpha(alpha, index, n) {
    return getSubAlpha(alpha, index, n, this.lagRatio, this.rateFunc);
  }
}

// ---------------------------------------------------------------------------
// Composition.
// ---------------------------------------------------------------------------

export function prepareAnimation(anim) {
  if (anim instanceof Animation) return anim;
  if (anim && typeof anim.build === "function") return anim.build();
  throw new TypeError(`${anim} cannot be converted to an animation`);
}

export class AnimationGroup extends Animation {
  constructor(...args) {
    const last = args[args.length - 1];
    const options = last && !(last instanceof Animation) && typeof last.build !== "function" && !Array.isArray(last) ? args.pop() : {};
    const list = args.length === 1 && Array.isArray(args[0]) ? args[0] : args;
    const animations = list.map(prepareAnimation);
    const { runTime = null, lagRatio = 0, group = null, timeSpan = null, ...rest } = options;
    const mobs = [...new Set(animations.map((a) => a.mobject))];
    const g = group || (mobs.every((m) => m instanceof VMobject) ? new VGroup() : new Group());
    if (!group) g.submobjects = mobs;
    super(g, { ...rest, lagRatio, timeSpan });
    this.animations = animations;
    this.group = g;
    this.buildAnimationsWithTimings(lagRatio);
    this.maxEndTime = Math.max(0, ...this.animsWithTimings.map((t) => t[2]));
    this.runTime = runTime === null ? this.maxEndTime : runTime;
    if (timeSpan) this.runTime = Math.max(this.runTime, timeSpan[1]);
  }

  buildAnimationsWithTimings(lagRatio) {
    this.animsWithTimings = [];
    let current = 0;
    for (const anim of this.animations) {
      const start = current;
      const end = start + anim.getRunTime();
      this.animsWithTimings.push([anim, start, end]);
      current = lerp(start, end, lagRatio);
    }
  }

  getAllMobjects() {
    return [this.group];
  }

  begin() {
    for (const anim of this.animations) anim.begin();
  }

  finish() {
    for (const anim of this.animations) anim.finish();
  }

  cleanUpFromScene(scene) {
    for (const anim of this.animations) anim.cleanUpFromScene(scene);
  }

  interpolate(alpha) {
    const time = this.timeSpannedAlpha(alpha) * this.maxEndTime;
    for (const [anim, start, end] of this.animsWithTimings) {
      const length = end - start;
      anim.interpolate(length === 0 ? 0 : clip((time - start) / length, 0, 1));
    }
  }
}

export class Succession extends AnimationGroup {
  constructor(...args) {
    const last = args[args.length - 1];
    const hasOptions = last && !(last instanceof Animation) && typeof last.build !== "function" && !Array.isArray(last);
    const options = hasOptions ? args.pop() : {};
    super(...args, { lagRatio: 1, ...options });
  }

  begin() {
    this.active = this.animations[0];
    this.active.begin();
  }

  finish() {
    this.active.finish();
  }

  interpolate(alpha) {
    const [index, subAlpha] = integerInterpolate(0, this.animations.length, this.timeSpannedAlpha(alpha));
    const anim = this.animations[index];
    if (anim !== this.active) {
      this.active.finish();
      anim.begin();
      this.active = anim;
    }
    anim.interpolate(subAlpha);
  }
}

export class LaggedStart extends AnimationGroup {
  constructor(...args) {
    const last = args[args.length - 1];
    const hasOptions = last && !(last instanceof Animation) && typeof last.build !== "function" && !Array.isArray(last);
    const options = hasOptions ? args.pop() : {};
    super(...args, { lagRatio: 0.05, ...options });
  }
}

export class LaggedStartMap extends LaggedStart {
  constructor(animFunc, group, { runTime = 2, lagRatio = 0.05, timeSpan = null, ...animOptions } = {}) {
    super(...group.submobjects.map((m) => animFunc(m, animOptions)), { runTime, lagRatio, group, timeSpan });
  }
}

// ---------------------------------------------------------------------------
// Transforms.
// ---------------------------------------------------------------------------

export class Transform extends Animation {
  constructor(mobject, targetMobject = null, { pathArc = 0, pathFunc = null, ...options } = {}) {
    super(mobject, options);
    this.targetMobject = targetMobject;
    this.pathFunc = pathFunc || (pathArc === 0 ? straightPath : pathAlongArc(pathArc));
  }

  begin() {
    this.targetMobject = this.createTarget();
    if (!this.targetMobject) throw new Error(`${this.constructor.name}: no target`);
    if (this.mobject.isAlignedWith(this.targetMobject)) {
      this.targetCopy = this.targetMobject;
    } else {
      this.targetCopy = this.targetMobject.copy();
      this.mobject.alignDataAndFamily(this.targetCopy);
    }
    super.begin();
  }

  createTarget() {
    return this.targetMobject;
  }

  cleanUpFromScene(scene) {
    super.cleanUpFromScene(scene);
    if (this.replaceMobjectWithTargetInScene) {
      scene.remove(this.mobject);
      scene.add(this.targetMobject);
    }
  }

  getAllMobjects() {
    return [this.mobject, this.startingMobject, this.targetMobject, this.targetCopy];
  }

  getAllFamiliesZipped() {
    return zipFamilies(this.mobject, this.startingMobject, this.targetCopy);
  }

  interpolateSubmobject(submob, start, targetCopy, alpha) {
    submob.interpolate(start, targetCopy, alpha, this.pathFunc);
  }
}

export class ReplacementTransform extends Transform {}
ReplacementTransform.prototype.replaceMobjectWithTargetInScene = true;

export class TransformFromCopy extends Transform {
  constructor(mobject, targetMobject, options = {}) {
    super(mobject.copy(), targetMobject, options);
  }
}
TransformFromCopy.prototype.replaceMobjectWithTargetInScene = true;

export class MoveToTarget extends Transform {
  constructor(mobject, options = {}) {
    if (!mobject.target) throw new Error("MoveToTarget called on a mobject without a target");
    super(mobject, mobject.target, options);
  }
}

export class ApplyFunction extends Transform {
  constructor(func, mobject, options = {}) {
    super(mobject, null, options);
    this.func = func;
  }

  createTarget() {
    return this.func(this.mobject.copy());
  }
}

export class FadeToColor extends Transform {
  constructor(mobject, color, options = {}) {
    super(mobject, mobject.copy().setColor(color), options);
  }
}

export class ScaleInPlace extends Transform {
  constructor(mobject, factor, options = {}) {
    super(mobject, mobject.copy().scale(factor), options);
  }
}

export class ShrinkToCenter extends ScaleInPlace {
  constructor(mobject, options = {}) {
    super(mobject, 0, options);
  }
}

export class Restore extends Transform {
  constructor(mobject, options = {}) {
    if (!mobject.savedState) throw new Error("Restore needs saveState() first");
    super(mobject, mobject.savedState, options);
  }
}

/** mob.animate.<method>(...)...: a MoveToTarget built from method calls. */
class AnimationBuilder {
  constructor(mobject) {
    this.mobject = mobject;
    this.mobject.generateTarget();
    this.animArgs = {};
  }

  build() {
    return new MoveToTarget(this.mobject, this.animArgs);
  }
}

Mobject.animationBuilder = (mobject) => {
  const builder = new AnimationBuilder(mobject);
  const callable = (args = {}) => {
    builder.animArgs = args;
    return proxy;
  };
  const proxy = new Proxy(callable, {
    get(_, name) {
      if (name === "build") return () => builder.build();
      const method = mobject.target[name];
      if (typeof method !== "function") return method;
      return (...args) => {
        method.apply(mobject.target, args);
        return proxy;
      };
    },
  });
  return proxy;
};

// ---------------------------------------------------------------------------
// Fading.
// ---------------------------------------------------------------------------

class Fade extends Transform {
  constructor(mobject, { shift = ORIGIN, scale = 1, ...options } = {}) {
    super(mobject, null, options);
    this.shiftVect = shift;
    this.scaleFactor = scale;
  }
}

export class FadeIn extends Fade {
  createTarget() {
    return this.mobject.copy();
  }

  createStartingMobject() {
    const start = this.mobject.copy();
    start.setOpacity(0);
    start.scale(1 / this.scaleFactor);
    start.shift(mul(this.shiftVect, -1));
    return start;
  }
}

export class FadeOut extends Fade {
  constructor(mobject, options = {}) {
    super(mobject, { remover: true, finalAlphaValue: 0, ...options });
  }

  createTarget() {
    const result = this.mobject.copy();
    result.setOpacity(0);
    result.shift(this.shiftVect);
    result.scale(this.scaleFactor);
    return result;
  }
}

export class FadeInFromPoint extends FadeIn {
  constructor(mobject, point, options = {}) {
    super(mobject, { shift: sub(mobject.getCenter(), point), scale: Infinity, ...options });
  }
}

export class FadeOutToPoint extends FadeOut {
  constructor(mobject, point, options = {}) {
    super(mobject, { shift: sub(point, mobject.getCenter()), scale: 0, ...options });
  }
}

/** Cross-fades one mobject into another while morphing their boxes. */
export class FadeTransform extends Transform {
  constructor(mobject, targetMobject, { stretch = true, dimToMatch = 1, ...options } = {}) {
    mobject.saveState();
    super(new Group(mobject, targetMobject.copy()), null, options);
    this.toAddOnCompletion = targetMobject;
    this.stretch = stretch;
    this.dimToMatch = dimToMatch;
  }

  createTarget() {
    return this.mobject.copy();
  }

  begin() {
    this.targetMobject = this.mobject;
    this.targetCopy = this.mobject;
    this.endingMobject = this.mobject.copy();
    Animation.prototype.begin.call(this);
    const start = this.startingMobject;
    const end = this.endingMobject;
    this.ghostTo(start.submobjects[1], start.submobjects[0]);
    this.ghostTo(end.submobjects[0], end.submobjects[1]);
  }

  ghostTo(source, target) {
    source.replace(target, this.dimToMatch, this.stretch);
    const leaf = target.familyMembersWithPoints()[0];
    if (leaf instanceof VMobject && source instanceof VMobject) {
      source.setFill(leaf.getFillColor()).setStroke(leaf.getStrokeColor(), leaf.getStrokeWidth());
    }
    source.setOpacity(0);
  }

  getAllFamiliesZipped() {
    return zipFamilies(this.mobject, this.startingMobject, this.endingMobject);
  }

  cleanUpFromScene(scene) {
    scene.remove(this.mobject);
    this.mobject.submobjects[0].restore();
    if (!this.remover) scene.add(this.toAddOnCompletion);
  }
}

export class FadeTransformPieces extends FadeTransform {
  begin() {
    this.mobject.submobjects[0].alignFamily(this.mobject.submobjects[1]);
    super.begin();
  }

  ghostTo(source, target) {
    zipFamilies(source, target).forEach(([s, t]) => super.ghostTo(s, t));
  }
}

export class VFadeIn extends Animation {
  interpolateSubmobject(submob, start, alpha) {
    if (!(submob instanceof VMobject)) return;
    submob.strokeOpacity = lerp(0, start.strokeOpacity, alpha);
    submob.fillOpacity = lerp(0, start.fillOpacity, alpha);
  }
}

export class VFadeOut extends VFadeIn {
  constructor(mobject, options = {}) {
    super(mobject, { remover: true, finalAlphaValue: 0, ...options });
  }

  interpolateSubmobject(submob, start, alpha) {
    super.interpolateSubmobject(submob, start, 1 - alpha);
  }
}

export class VFadeInThenOut extends VFadeIn {
  constructor(mobject, options = {}) {
    super(mobject, { rateFunc: thereAndBack, remover: true, finalAlphaValue: 0.5, ...options });
  }
}

// ---------------------------------------------------------------------------
// Creation.
// ---------------------------------------------------------------------------

class ShowPartial extends Animation {
  interpolateSubmobject(submob, start, alpha) {
    submob.pointwiseBecomePartial(start, ...this.getBounds(alpha));
  }
}

export class ShowCreation extends ShowPartial {
  constructor(mobject, options = {}) {
    super(mobject, { lagRatio: 1, ...options });
  }

  getBounds(alpha) {
    return [0, alpha];
  }
}
export { ShowCreation as Create };

export class Uncreate extends ShowCreation {
  constructor(mobject, options = {}) {
    super(mobject, { rateFunc: (t) => smooth(1 - t), remover: true, ...options });
  }
}

export class ShowPassingFlash extends ShowPartial {
  constructor(mobject, { timeWidth = 0.1, ...options } = {}) {
    super(mobject, { remover: true, ...options });
    this.timeWidth = timeWidth;
  }

  getBounds(alpha) {
    const upper = lerp(0, 1 + this.timeWidth, alpha);
    const lower = upper - this.timeWidth;
    return [Math.max(lower, 0), Math.min(upper, 1)];
  }

  finish() {
    super.finish();
    for (const [submob, start] of this.getAllFamiliesZipped()) submob.pointwiseBecomePartial(start, 0, 1);
  }
}

export class ShowCreationThenDestruction extends ShowPassingFlash {
  constructor(mobject, options = {}) {
    super(mobject, { timeWidth: 2, ...options });
  }
}

/** A stroke that travels along a path with a Gaussian brightness profile. */
export class VShowPassingFlash extends Animation {
  constructor(vmobject, { timeWidth = 0.3, taperWidth = 0.05, ...options } = {}) {
    super(vmobject, { remover: true, ...options });
    this.timeWidth = timeWidth;
    this.taperWidth = taperWidth;
  }

  taperKernel(x) {
    if (x < this.taperWidth) return x;
    if (x > 1 - this.taperWidth) return 1 - x;
    return 1;
  }

  begin() {
    this.widths = new Map();
    for (const sm of this.mobject.getFamily()) {
      if (!(sm instanceof VMobject)) continue;
      const n = Math.max(sm.points.length, 1);
      const base = sm.strokeProfile || Array.from({ length: n }, () => sm.strokeWidth);
      this.widths.set(sm, base.map((w, i) => w * this.taperKernel(n > 1 ? i / (n - 1) : 0)));
    }
    super.begin();
  }

  interpolateSubmobject(submob, start, alpha) {
    const widths = this.widths.get(submob);
    if (!widths) return;
    const tw = this.timeWidth;
    const sigma = tw / 6;
    const mu = lerp(-tw / 2, 1 + tw / 2, alpha);
    const n = widths.length;
    submob.strokeProfile = widths.map((w, i) => {
      const x = n > 1 ? i / (n - 1) : 0;
      return Math.abs(x - mu) > 3 * sigma ? 0 : w * Math.exp(-0.5 * ((x - mu) / sigma) ** 2);
    });
  }

  finish() {
    super.finish();
    for (const [submob, start] of this.getAllFamiliesZipped()) {
      if (submob instanceof VMobject) submob.matchStyle(start);
    }
  }
}

export class FlashAround extends VShowPassingFlash {
  constructor(mobject, { timeWidth = 1, taperWidth = 0, strokeWidth = 4, color = COLORS.YELLOW, buff = SMALL_BUFF, nInsertedCurves = 100, ...options } = {}) {
    const path = FlashAround.getPath(mobject, buff);
    path.insertNCurves(nInsertedCurves);
    path.setStroke(color, strokeWidth);
    super(path, { timeWidth, taperWidth, ...options });
  }

  static getPath(mobject, buff) {
    return new SurroundingRectangle(mobject, { buff });
  }
}

export class FlashUnder extends FlashAround {
  static getPath(mobject, buff) {
    return new Underline(mobject, { buff, stretchFactor: 1 });
  }
}

export class DrawBorderThenFill extends Animation {
  constructor(vmobject, { runTime = 2, rateFunc = doubleSmooth, strokeWidth = 2, strokeColor = null, ...options } = {}) {
    super(vmobject, { runTime, rateFunc, ...options });
    this.outlineStrokeWidth = strokeWidth;
    this.outlineStrokeColor = strokeColor;
  }

  begin() {
    this.crossed = new Set();
    this.outline = this.getOutline();
    super.begin();
    this.mobject.matchStyle(this.outline);
  }

  getOutline() {
    const outline = this.mobject.copy();
    outline.setFill(null, 0);
    for (const sm of outline.familyMembersWithPoints()) {
      sm.setStroke(this.outlineStrokeColor || sm.getStrokeColor(), this.outlineStrokeWidth, null, false);
    }
    return outline;
  }

  getAllMobjects() {
    return [this.mobject, this.startingMobject, this.outline];
  }

  interpolateSubmobject(submob, start, outline, alpha) {
    const [index, subAlpha] = integerInterpolate(0, 2, alpha);
    if (index === 1 && !this.crossed.has(submob)) {
      submob.points = outline.points.map((p) => [...p]);
      outline.copyStyleInto(submob);
      this.crossed.add(submob);
    }
    if (index === 0) submob.pointwiseBecomePartial(outline, 0, subAlpha);
    else submob.interpolate(outline, start, subAlpha);
  }
}

export class Write extends DrawBorderThenFill {
  constructor(vmobject, { runTime = -1, lagRatio = -1, rateFunc = linear, strokeColor = null, ...options } = {}) {
    const familySize = vmobject.familyMembersWithPoints().length;
    const [defaultRun, defaultLag] = writeDefaults(familySize);
    super(vmobject, {
      runTime: runTime < 0 ? defaultRun : runTime,
      lagRatio: lagRatio < 0 ? defaultLag : lagRatio,
      rateFunc,
      strokeColor: strokeColor || vmobject.familyMembersWithPoints()[0]?.getColor() || COLORS.WHITE,
      ...options,
    });
  }
}

export class ShowIncreasingSubsets extends Animation {
  constructor(group, { intFunc = Math.round, ...options } = {}) {
    super(group, options);
    this.allSubmobs = [...group.submobjects];
    this.intFunc = intFunc;
  }

  interpolateMobject(alpha) {
    const index = Math.trunc(this.intFunc(this.rateFunc(alpha) * this.allSubmobs.length));
    this.mobject.submobjects = this.allSubmobs.slice(0, index);
  }
}

export class ShowSubmobjectsOneByOne extends ShowIncreasingSubsets {
  constructor(group, options = {}) {
    super(group, { intFunc: Math.ceil, ...options });
  }

  interpolateMobject(alpha) {
    const index = Math.trunc(this.intFunc(this.rateFunc(alpha) * this.allSubmobs.length));
    this.mobject.submobjects = index > 0 ? [this.allSubmobs[index - 1]] : [];
  }
}

// ---------------------------------------------------------------------------
// Growing, indication, movement.
// ---------------------------------------------------------------------------

export class GrowFromPoint extends Transform {
  constructor(mobject, point, { pointColor = null, ...options } = {}) {
    super(mobject, null, options);
    this.point = point;
    this.pointColor = pointColor;
  }

  createTarget() {
    return this.mobject.copy();
  }

  createStartingMobject() {
    const start = this.mobject.copy();
    start.scale(0);
    start.moveTo(this.point);
    if (this.pointColor) start.setColor(this.pointColor);
    return start;
  }
}

export class GrowFromCenter extends GrowFromPoint {
  constructor(mobject, options = {}) {
    super(mobject, mobject.getCenter(), options);
  }
}

export class GrowFromEdge extends GrowFromPoint {
  constructor(mobject, edge, options = {}) {
    super(mobject, mobject.getBoundingBoxPoint(edge), options);
  }
}

export class GrowArrow extends GrowFromPoint {
  constructor(arrow, options = {}) {
    super(arrow, arrow.getStart(), options);
  }
}

export class Indicate extends Transform {
  constructor(mobject, { scaleFactor = 1.2, color = COLORS.YELLOW, rateFunc = thereAndBack, ...options } = {}) {
    super(mobject, null, { rateFunc, ...options });
    this.scaleFactor = scaleFactor;
    this.color = color;
  }

  createTarget() {
    return this.mobject.copy().scale(this.scaleFactor).setColor(this.color);
  }
}

export class Flash extends AnimationGroup {
  constructor(point, { color = COLORS.YELLOW, lineLength = 0.2, numLines = 12, flashRadius = 0.3, lineStrokeWidth = 3, runTime = 1, ...options } = {}) {
    const center = point instanceof Mobject ? point.getCenter() : point;
    const lines = new VGroup();
    for (let k = 0; k < numLines; k++) {
      const line = new Line(ORIGIN, [lineLength, 0]);
      line.shift([flashRadius - lineLength, 0]);
      line.rotate((k * TAU) / numLines, { aboutPoint: ORIGIN });
      lines.add(line);
    }
    lines.setStroke(color, lineStrokeWidth);
    lines.shift(center);
    super(...lines.submobjects.map((l) => new ShowCreationThenDestruction(l)), { group: lines, runTime, ...options });
  }
}

class AnimationOnSurroundingRectangle extends AnimationGroup {
  constructor(mobject, RectAnimation, { strokeWidth = 2, strokeColor = COLORS.YELLOW, buff = SMALL_BUFF, ...options } = {}) {
    const rect = new SurroundingRectangle(mobject, { strokeWidth, strokeColor, buff });
    super(new RectAnimation(rect, options));
  }
}

export class ShowCreationThenFadeOut extends Succession {
  constructor(mobject, options = {}) {
    super(new ShowCreation(mobject), new FadeOut(mobject), { remover: true, ...options });
  }
}

export class ShowPassingFlashAround extends AnimationOnSurroundingRectangle {
  constructor(mobject, options = {}) {
    super(mobject, ShowPassingFlash, options);
  }
}

export class ShowCreationThenDestructionAround extends AnimationOnSurroundingRectangle {
  constructor(mobject, options = {}) {
    super(mobject, ShowCreationThenDestruction, options);
  }
}

export class ShowCreationThenFadeAround extends AnimationOnSurroundingRectangle {
  constructor(mobject, options = {}) {
    super(mobject, ShowCreationThenFadeOut, options);
  }
}

export class Rotating extends Animation {
  constructor(mobject, { angle = TAU, aboutPoint = null, aboutEdge = null, runTime = 5, rateFunc = linear, ...options } = {}) {
    super(mobject, { runTime, rateFunc, ...options });
    this.angle = angle;
    this.aboutPoint = aboutPoint;
    this.aboutEdge = aboutEdge;
  }

  interpolateMobject(alpha) {
    const pairs = zipFamilies(this.mobject, this.startingMobject);
    for (const [m, s] of pairs) m.points = s.points.map((p) => [...p]);
    this.mobject.rotate(this.rateFunc(this.timeSpannedAlpha(alpha)) * this.angle, {
      aboutPoint: this.aboutPoint ?? (this.aboutEdge === null ? ORIGIN : null),
      aboutEdge: this.aboutEdge,
    });
  }
}

export class Rotate extends Rotating {
  constructor(mobject, angle = PI, options = {}) {
    super(mobject, { angle, runTime: 1, rateFunc: smooth, aboutEdge: ORIGIN, ...options });
  }
}

export class MoveAlongPath extends Animation {
  constructor(mobject, path, options = {}) {
    super(mobject, options);
    this.path = path;
  }

  interpolateMobject(alpha) {
    this.mobject.moveTo(this.path.pointFromProportion(this.rateFunc(alpha)));
  }
}

export class UpdateFromFunc extends Animation {
  constructor(mobject, updateFunction, options = {}) {
    super(mobject, options);
    this.updateFunction = updateFunction;
  }

  interpolateMobject() {
    this.updateFunction(this.mobject);
  }
}

export class UpdateFromAlphaFunc extends Animation {
  constructor(mobject, updateFunction, options = {}) {
    super(mobject, options);
    this.updateFunction = updateFunction;
  }

  interpolateMobject(alpha) {
    this.updateFunction(this.mobject, this.rateFunc(this.timeSpannedAlpha(alpha)));
  }
}

// ---------------------------------------------------------------------------
// Numbers (animation/numbers.py): driven linearly, as in manim.
// ---------------------------------------------------------------------------

export class ChangingDecimal extends Animation {
  constructor(decimal, numberUpdateFunc, options = {}) {
    super(decimal, options);
    this.numberUpdateFunc = numberUpdateFunc;
  }

  interpolateMobject(alpha) {
    this.mobject.setValue(this.numberUpdateFunc(this.timeSpannedAlpha(alpha)));
  }
}

export class ChangeDecimalToValue extends ChangingDecimal {
  constructor(decimal, targetNumber, options = {}) {
    const start = decimal.getValue();
    super(decimal, (a) => lerp(start, targetNumber, a), options);
  }
}

export class CountInFrom extends ChangingDecimal {
  constructor(decimal, sourceNumber = 0, options = {}) {
    const start = decimal.getValue();
    super(decimal, (a) => lerp(sourceNumber, start, clip(a, 0, 1)), options);
  }
}

/** Tweens a ValueTracker; dependents follow through their updaters. */
export class ChangeValue extends Animation {
  constructor(tracker, value, options = {}) {
    super(tracker, options);
    this.endValue = value;
  }

  begin() {
    this.startValue = this.mobject.getValue();
    super.begin();
  }

  interpolateMobject(alpha) {
    this.mobject.setValue(lerp(this.startValue, this.endValue, this.rateFunc(this.timeSpannedAlpha(alpha))));
  }
}

// ---------------------------------------------------------------------------
// Matching parts (animation/transform_matching_parts.py).
// ---------------------------------------------------------------------------

export class TransformMatchingParts extends AnimationGroup {
  constructor(source, target, {
    matchedPairs = [], matchAnimation = Transform, mismatchAnimation = Transform,
    runTime = 2, lagRatio = 0, ...animConfig
  } = {}) {
    const state = {
      sourcePieces: source.familyMembersWithPoints(),
      targetPieces: target.familyMembersWithPoints(),
      anims: [],
    };
    const addTransform = (s, t) => {
      const sp = s.familyMembersWithPoints();
      const tp = t.familyMembersWithPoints();
      if (!sp.length || !tp.length) return;
      if (!sp.every((c) => state.sourcePieces.includes(c)) || !tp.every((c) => state.targetPieces.includes(c))) return;
      const Kind = s.hasSameShapeAs(t) ? matchAnimation : mismatchAnimation;
      state.anims.push(new Kind(s, t, animConfig));
      state.sourcePieces = state.sourcePieces.filter((c) => !sp.includes(c));
      state.targetPieces = state.targetPieces.filter((c) => !tp.includes(c));
    };
    for (const [s, t] of matchedPairs) addTransform(s, t);
    for (const s of [...state.sourcePieces]) {
      for (const t of [...state.targetPieces]) if (s.hasSameShapeAs(t)) addTransform(s, t);
    }
    const claimed = (piece) => state.anims.some((a) => a.mobject.getFamily().includes(piece));
    for (const s of state.sourcePieces) {
      if (!claimed(s)) state.anims.push(new FadeOutToPoint(s, target.getCenter(), animConfig));
    }
    for (const t of state.targetPieces) {
      if (!claimed(t)) state.anims.push(new FadeInFromPoint(t, source.getCenter(), animConfig));
    }
    super(...state.anims, { runTime, lagRatio });
    this.source = source;
    this.target = target;
  }

  cleanUpFromScene(scene) {
    super.cleanUpFromScene(scene);
    scene.remove(this.mobject);
    scene.remove(this.source);
    scene.add(this.target);
  }
}

export class TransformMatchingShapes extends TransformMatchingParts {}

/**
 * TransformMatchingStrings / TransformMatchingTex: glyphs matched by their
 * TeX symbols, longest common runs first; keyMap pairs named parts.
 */
export class TransformMatchingStrings extends TransformMatchingParts {
  constructor(source, target, { matchedKeys = [], keyMap = {}, matchedPairs = [], ...options } = {}) {
    const blocks = [];
    const sourceGlyphs = source.glyphs ? source.glyphs() : source.familyMembersWithPoints();
    const targetGlyphs = target.glyphs ? target.glyphs() : target.familyMembersWithPoints();
    const used1 = new Set();
    const used2 = new Set();
    for (const [k1, k2] of Object.entries(keyMap)) blocks.push([source.get(k1), target.get(k2)]);
    for (const key of matchedKeys) blocks.push([source.get(key), target.get(key)]);
    for (const [a, b] of blocks) {
      a.familyMembersWithPoints().forEach((g) => used1.add(g));
      b.familyMembersWithPoints().forEach((g) => used2.add(g));
    }
    const syms1 = sourceGlyphs.map((g) => (used1.has(g) ? "\u0000used1" : g.symbol ?? ""));
    const syms2 = targetGlyphs.map((g) => (used2.has(g) ? "\u0000used2" : g.symbol ?? ""));
    for (const [i, j, size] of matchingBlocks(syms1, syms2)) {
      blocks.push([new VGroup(...sourceGlyphs.slice(i, i + size)), new VGroup(...targetGlyphs.slice(j, j + size))]);
    }
    super(source, target, { matchedPairs: [...matchedPairs, ...blocks], ...options });
  }
}

export class TransformMatchingTex extends TransformMatchingStrings {}
