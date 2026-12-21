// motion/shapes.js: manim's geometry, with manim's defaults.
//
// Each constructor follows manimlib/mobject/geometry.py and
// mobject/shape_matchers.py: same control points, colours, widths and
// buffers, so a slide built from these looks as the scene would in manim.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import {
  COLORS, DOWN, LEFT, MED_SMALL_BUFF, ORIGIN, PI, RIGHT, SMALL_BUFF, TAU, UP,
  add, angleOfVector, lerp, mul, norm, quadraticBezierPointsForArc, rotateVector, sub,
} from "./core.js";
import { Mobject, VMobject } from "./mobject.js";
import { svgPathToPoints } from "./svgpath.js";

const DEFAULT_DOT_RADIUS = 0.08;

export class Arc extends VMobject {
  constructor({ startAngle = 0, angle = TAU / 4, radius = 1, nComponents = null, arcCenter = ORIGIN, ...style } = {}) {
    super(style);
    const n = nComponents ?? Math.trunc(15 * (Math.abs(angle) / TAU)) + 1;
    this.points = quadraticBezierPointsForArc(angle, n);
    this.rotate(startAngle, { aboutPoint: ORIGIN });
    this.scale(radius, { aboutPoint: ORIGIN });
    this.shift(arcCenter);
  }
}

export class Circle extends Arc {
  constructor({ startAngle = 0, strokeColor = COLORS.RED, ...rest } = {}) {
    super({ startAngle, angle: TAU, strokeColor, ...rest });
  }

  /** manim's Circle.surround: replace, then grow by buff on each side. */
  surround(mobject, { buff = MED_SMALL_BUFF } = {}) {
    this.replace(mobject, 0, false);
    this.stretch((this.getWidth() + 2 * buff) / this.getWidth(), 0);
    this.stretch((this.getHeight() + 2 * buff) / this.getHeight(), 1);
    return this;
  }
}

export class Dot extends Circle {
  constructor({ point = ORIGIN, radius = DEFAULT_DOT_RADIUS, fillColor = COLORS.WHITE, ...rest } = {}) {
    super({ arcCenter: point, radius, strokeColor: COLORS.BLACK, strokeWidth: 0, fillOpacity: 1, fillColor, ...rest });
  }
}

export class Ellipse extends Circle {
  constructor({ width = 2, height = 1, ...rest } = {}) {
    super(rest);
    this.setWidth(width, true);
    this.setHeight(height, true);
  }
}

export class Annulus extends VMobject {
  constructor({ innerRadius = 1, outerRadius = 2, center = ORIGIN, ...style } = {}) {
    super({ fillColor: COLORS.GREY_B, fillOpacity: 1, strokeWidth: 0, ...style });
    this.addSubpath(quadraticBezierPointsForArc(TAU).map((p) => mul(p, outerRadius)));
    this.addSubpath(quadraticBezierPointsForArc(-TAU).map((p) => mul(p, innerRadius)));
    this.shift(center);
  }
}

export class Polygon extends VMobject {
  constructor(vertices, style = {}) {
    super(style);
    this.setPointsAsCorners([...vertices, vertices[0]]);
  }

  getVertices() {
    return this.points.filter((_, i) => i % 2 === 0).slice(0, -1);
  }
}

export class Polyline extends VMobject {
  constructor(vertices, style = {}) {
    super(style);
    this.setPointsAsCorners(vertices);
  }
}

export class RegularPolygon extends Polygon {
  constructor({ n = 6, radius = 1, startAngle = null, ...style } = {}) {
    const start = startAngle ?? (n % 2) * (PI / 2);
    const startVect = rotateVector(mul(RIGHT, radius), start);
    super(Array.from({ length: n }, (_, k) => rotateVector(startVect, (k * TAU) / n)), style);
  }
}

export class Triangle extends RegularPolygon {
  constructor(options = {}) {
    super({ n: 3, ...options });
  }
}

export class Rectangle extends Polygon {
  constructor({ width = 4, height = 2, ...style } = {}) {
    super([[1, 1], [-1, 1], [-1, -1], [1, -1]], style);
    this.setWidth(width, true);
    this.setHeight(height, true);
  }

  /** manim's Rectangle.surround: the mobject's shape plus buff on each side. */
  surround(mobject, buff = SMALL_BUFF) {
    this.setShape(mobject.getWidth() + 2 * buff, mobject.getHeight() + 2 * buff);
    return this.moveTo(mobject);
  }
}

export class Square extends Rectangle {
  constructor({ sideLength = 2, ...style } = {}) {
    super({ width: sideLength, height: sideLength, ...style });
  }
}

export class SurroundingRectangle extends Rectangle {
  constructor(mobject, { buff = SMALL_BUFF, color = COLORS.YELLOW, ...style } = {}) {
    super({ color, ...style });
    this.buff = buff;
    this.surround(mobject, buff);
  }
}

export class BackgroundRectangle extends SurroundingRectangle {
  constructor(mobject, { color = COLORS.BLACK, strokeWidth = 0, fillOpacity = 0.75, buff = 0, ...style } = {}) {
    super(mobject, { color, strokeWidth, fillOpacity, buff, ...style });
  }
}

export class Line extends VMobject {
  constructor(start = LEFT, end = RIGHT, { buff = 0, pathArc = 0, ...style } = {}) {
    super(style);
    this.buff = buff;
    this.pathArc = pathArc;
    this.setPointsByEnds(pointify(start, end, 1), pointify(end, start, 1), buff, pathArc);
  }

  setPointsByEnds(start, end, buff = 0, pathArc = 0) {
    this.points = [[...start]];
    if (Math.abs(pathArc) < 1e-3) {
      this.addLineTo(end);
    } else {
      const nComponents = Math.ceil((8 * Math.abs(pathArc)) / TAU);
      const arc = quadraticBezierPointsForArc(pathArc, nComponents);
      const targetVect = sub(end, start);
      const currVect = sub(arc[arc.length - 1], arc[0]);
      const angle = angleOfVector(targetVect) - angleOfVector(currVect);
      const scale = norm(targetVect) / norm(currVect);
      const placed = arc.map((p) => mul(rotateVector(p, angle), scale));
      const shift = sub(start, placed[0]);
      this.points.push(...placed.slice(1).map((p) => add(p, shift)));
    }
    if (buff > 0) {
      const length = this.getArcLength();
      const alpha = Math.min(buff / length, 0.5);
      this.pointwiseBecomePartial(this, alpha, 1 - alpha);
    }
    return this;
  }

  getStart() { return this.points[0]; }
  getEnd() { return this.points[this.points.length - 1]; }
  getVector() { return sub(this.getEnd(), this.getStart()); }
  getAngle() { return angleOfVector(this.getVector()); }

  putStartAndEndOn(start, end) {
    return this.setPointsByEnds(start, end, 0, this.pathArc);
  }
}

/** A mobject's boundary point toward another point, or the point itself. */
function pointify(mobOrPoint, other, directionSign) {
  if (Array.isArray(mobOrPoint)) return [...mobOrPoint];
  const otherCenter = Array.isArray(other) ? other : other.getCenter();
  const vect = sub(otherCenter, mobOrPoint.getCenter());
  const d = mul(vect, directionSign / (norm(vect) || 1));
  const [dl, center, ur] = mobOrPoint.getBoundingBox();
  const corner = sub(ur, center);
  const ratio = Math.max(
    corner[0] ? Math.abs(d[0] / corner[0]) : 0,
    corner[1] ? Math.abs(d[1] / corner[1]) : 0,
  );
  void dl;
  return ratio ? add(center, mul(d, 1 / ratio)) : center;
}

export class DashedLine extends Line {
  constructor(start = LEFT, end = RIGHT, { dashLength = 0.05, positiveSpaceRatio = 0.5, singlePath = false, ...rest } = {}) {
    super(start, end, rest);
    const length = this.getArcLength();
    const nDashes = Math.max(1, Math.ceil(length / dashLength / 2));
    const full = 1 / nDashes;
    const part = full * positiveSpaceRatio;
    const source = this.copy();
    this.points = [];
    for (let k = 0; k < nDashes; k++) {
      const alpha = (k * full) / (1 - full + part);
      const dash = source.copy().pointwiseBecomePartial(source, alpha, Math.min(1, alpha + part / (1 - full + part)));
      if (singlePath) this.addSubpath(dash.points);
      else this.add(dash);
    }
  }

  getStart() {
    if (this.points.length) return this.points[0];
    return this.submobjects[0]?.getStart() ?? this.getCenter();
  }

  getEnd() {
    if (this.points.length) return this.points[this.points.length - 1];
    return this.submobjects[this.submobjects.length - 1]?.getEnd() ?? this.getCenter();
  }

  getArcLength() {
    if (this.points.length) return super.getArcLength();
    return this.submobjects.reduce((sum, sm) => sum + sm.getArcLength(), 0);
  }
}

export class Arrow extends Line {
  constructor(start = LEFT, end = RIGHT, {
    buff = MED_SMALL_BUFF, thickness = 3, tipWidthRatio = 5, tipAngle = PI / 3,
    maxTipLengthToLengthRatio = 0.5, maxWidthToLengthRatio = 0.1,
    fillColor = COLORS.GREY_B, ...style
  } = {}) {
    // Line's constructor calls setPointsByEnds, which needs these first.
    Arrow.pending = { thickness, tipWidthRatio, tipAngle, maxTipLengthToLengthRatio, maxWidthToLengthRatio };
    super(start, end, { buff, fillColor, fillOpacity: 1, strokeWidth: 0, ...style });
    Object.assign(this, Arrow.pending);
    Arrow.pending = null;
  }

  dims() {
    return this.thickness === undefined ? Arrow.pending : this;
  }

  getKeyDimensions(length) {
    const d = this.dims();
    let width = d.thickness * 0.015;
    const wRatio = d.maxWidthToLengthRatio / (width / length);
    if (wRatio < 1) width *= wRatio;
    let tipWidth = d.tipWidthRatio * width;
    let tipLength = tipWidth / (2 * Math.tan(d.tipAngle / 2));
    const tRatio = d.maxTipLengthToLengthRatio / (tipLength / length);
    if (tRatio < 1) {
      tipLength *= tRatio;
      tipWidth *= tRatio;
    }
    return [width, tipWidth, tipLength];
  }

  setPointsByEnds(start0, end0, buff = 0, pathArc = 0) {
    let vect = sub(end0, start0);
    let length = Math.max(norm(vect), 1e-8);
    const unit = mul(vect, 1 / length);
    const [width, tipWidth, tipLength] = this.getKeyDimensions(length - buff);
    let start = start0;
    let end = end0;
    let arc = pathArc;
    let R = 0;
    if (pathArc === 0) {
      start = add(start, mul(unit, buff));
      end = sub(end, mul(unit, buff));
    } else {
      R = length / 2 / Math.sin(pathArc / 2);
      const mid = mul(add(start, end), 0.5);
      const center = add(mid, mul(rotateVector(mul(vect, 0.5), PI / 2), 1 / Math.tan(pathArc / 2)));
      start = add(center, rotateVector(sub(start, center), buff / R));
      end = add(center, rotateVector(sub(end, center), -buff / R));
      arc -= (2 * buff + tipLength) / R;
    }
    vect = sub(end, start);
    length = norm(vect);
    let points1;
    let points2;
    if (arc === 0) {
      points1 = [[length - tipLength, 0], [0.5 * (length - tipLength), 0], [0, 0]].map((p) => add(p, [0, width / 2]));
      points2 = [...points1].reverse().map((p) => add(p, [0, -width]));
    } else {
      const base = quadraticBezierPointsForArc(arc);
      const place = (pts, r) => pts.map((p) => add(rotateVector(mul(p, r), PI / 2 - arc), [0, -R]));
      points1 = place(base, R + width / 2);
      points2 = place([...base].reverse(), R - width / 2);
    }
    this.points = points1.map((p) => [...p]);
    this.addLineTo([0, tipWidth / 2]);
    this.addLineTo([-tipLength, 0]);
    this.tipIndex = this.points.length - 1;
    this.addLineTo([0, -tipWidth / 2]);
    this.addLineTo(points2[0]);
    this.addSubpath(points2);
    this.addLineTo(points1[0]);
    this.rotate(angleOfVector(vect) - this.getAngle());
    this.shift(sub(start, this.getStart()));
    return this;
  }

  getStart() {
    const p = this.points;
    return mul(add(p[0], p[p.length - 3]), 0.5);
  }

  getEnd() {
    return this.points[this.tipIndex];
  }
}

export class Vector extends Arrow {
  constructor(direction = RIGHT, options = {}) {
    super(ORIGIN, direction, { buff: 0, ...options });
  }
}

export class Underline extends Line {
  constructor(mobject, { buff = SMALL_BUFF, strokeColor = COLORS.WHITE, strokeWidth = [0, 3, 3, 0], stretchFactor = 1.2, ...style } = {}) {
    super(LEFT, RIGHT, style);
    if (Array.isArray(strokeWidth)) this.insertNCurves(strokeWidth.length - 2);
    this.setStroke(strokeColor, strokeWidth);
    this.setWidth(mobject.getWidth() * stretchFactor);
    this.nextTo(mobject, DOWN, { buff });
  }
}

/** A VMobject from an SVG path string (coordinates as given; y up). */
export class SVGPathMobject extends VMobject {
  constructor(d, style = {}) {
    super(style);
    this.points = svgPathToPoints(d);
  }
}

/**
 * A raster or SVG image positioned in manim scene coordinates.
 * Works with moveTo, nextTo, scale, FadeIn, FadeOut, and .animate.
 */
export class ImageMobject extends Mobject {
  constructor(src, { width = 4, height = 3, opacity = 1, preserveAspectRatio = "xMidYMid meet", clipCircle = false } = {}) {
    super();
    this.src = src;
    this.opacity = opacity;
    this.preserveAspectRatio = preserveAspectRatio;
    this.clipCircle = clipCircle;
    const hw = width / 2;
    const hh = height / 2;
    this.points = [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]];
  }

  copyStyleInto(clone) {
    clone.src = this.src;
    clone.opacity = this.opacity;
    clone.preserveAspectRatio = this.preserveAspectRatio;
    clone.clipCircle = this.clipCircle;
    clone.fixedInFrame = this.fixedInFrame;
  }

  setOpacity(opacity, recurse = true) {
    this.opacity = opacity;
    if (recurse) {
      for (const sm of this.submobjects) sm.setOpacity(opacity, true);
    }
    return this;
  }

  getOpacity() {
    return this.opacity;
  }

  fade(darkness = 0.5, recurse = true) {
    this.opacity *= 1 - darkness;
    if (recurse) {
      for (const sm of this.submobjects) sm.fade(darkness, true);
    }
    return this;
  }

  interpolate(m1, m2, alpha, pathFunc) {
    super.interpolate(m1, m2, alpha, pathFunc);
    if (m1 instanceof ImageMobject && m2 instanceof ImageMobject) {
      this.opacity = lerp(m1.opacity, m2.opacity, alpha);
    }
    return this;
  }
}

export { UP };
