// motion/coordinates.js: number lines, axes and function graphs.
//
// Ports manimlib's mobject/number_line.py, mobject/coordinate_systems.py
// (Axes) and mobject/functions.py (ParametricCurve, FunctionGraph), with
// the same defaults: GREY_B axes 2 wide, ticks 0.1 tall every unit,
// graphs sampled five times per tick and smoothed with manim's
// approximate quadratic handles, YELLOW function graphs.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import {
  COLORS, DOWN, LEFT, MED_SMALL_BUFF, ORIGIN, PI, RIGHT, UP, add, getSubpaths,
  lerpPoint, mul, sub,
} from "./core.js";
import { VGroup, VMobject } from "./mobject.js";
import { Line } from "./shapes.js";
import { DecimalNumber, Tex } from "./tex.js";

/** manimlib.utils.bezier.approx_smooth_quadratic_bezier_handles. */
export function approxSmoothQuadraticBezierHandles(points) {
  const n = points.length;
  if (n === 1) return [points[0]];
  if (n === 2) return [lerpPoint(points[0], points[1], 0.5)];
  const toRight = [];
  const toLeft = [];
  const rev = [...points].reverse();
  for (let i = 0; i + 2 < n; i++) {
    toRight.push(add(add(mul(points[i], 0.25), points[i + 1]), mul(points[i + 2], -0.25)));
    toLeft.push(add(add(mul(rev[i], 0.25), rev[i + 1]), mul(rev[i + 2], -0.25)));
  }
  const closed = Math.abs(points[0][0] - points[n - 1][0]) <= 1e-8 + 1e-5 * Math.abs(points[n - 1][0]) &&
    Math.abs(points[0][1] - points[n - 1][1]) <= 1e-8 + 1e-5 * Math.abs(points[n - 1][1]);
  let lastStr;
  let lastStl;
  if (closed) {
    lastStr = add(add(mul(points[n - 2], 0.25), points[n - 1]), mul(points[1], -0.25));
    lastStl = add(add(mul(points[1], 0.25), points[0]), mul(points[n - 2], -0.25));
  } else {
    lastStr = toLeft[0];
    lastStl = toRight[0];
  }
  const first = [...toRight, lastStr];
  const second = [lastStl, ...[...toLeft].reverse()];
  return first.map((p, i) => mul(add(p, second[i]), 0.5));
}

/** VMobject.change_anchor_mode("approx_smooth"), applied to every subpath. */
export function makeSmooth(vmob) {
  const subpaths = getSubpaths(vmob.points);
  const out = [];
  for (const sp of subpaths) {
    const anchors = sp.filter((_, i) => i % 2 === 0);
    const handles = approxSmoothQuadraticBezierHandles(anchors);
    const path = sp.map((p) => [...p]);
    handles.forEach((h, k) => { path[2 * k + 1] = [...h]; });
    for (let k = 0; 2 * k + 2 < path.length; k++) {
      const [a0, h, a1] = [path[2 * k], path[2 * k + 1], path[2 * k + 2]];
      if ((a0[0] === h[0] && a0[1] === h[1]) || (h[0] === a1[0] && h[1] === a1[1])) {
        path[2 * k + 1] = lerpPoint(a0, a1, 0.5);
      }
    }
    if (out.length) out.push(out[out.length - 1]);
    out.push(...path);
  }
  vmob.points = out;
  return vmob;
}

function arange(start, stop, step) {
  const out = [];
  const n = Math.ceil((stop - start) / step - 1e-12);
  for (let i = 0; i < n; i++) out.push(start + i * step);
  return out;
}

export class ParametricCurve extends VMobject {
  constructor(tFunc, { tRange = [0, 1, 0.1], discontinuities = [], epsilon = 1e-8, useSmoothing = true, ...style } = {}) {
    super(style);
    this.tFunc = tFunc;
    this.tRange = tRange;
    const [tMin, tMax, step] = tRange;
    const jumps = discontinuities.filter((j) => j > tMin && j < tMax);
    const bounds = [tMin, tMax, ...jumps.map((j) => j - epsilon), ...jumps.map((j) => j + epsilon)].sort((a, b) => a - b);
    for (let i = 0; i + 1 < bounds.length; i += 2) {
      const ts = [...arange(bounds[i], bounds[i + 1], step), bounds[i + 1]];
      const pts = ts.map((t) => tFunc(t));
      if (this.points.length) this.startNewPath(pts[0]);
      else this.points = [pts[0]];
      for (const p of pts.slice(1)) this.addLineTo(p);
    }
    if (useSmoothing) makeSmooth(this);
  }
}

export class FunctionGraph extends ParametricCurve {
  constructor(fn, { xRange = [-8, 8, 0.25], color = COLORS.YELLOW, ...rest } = {}) {
    super((t) => [t, fn(t)], { tRange: xRange, color, ...rest });
    this.function = fn;
  }
}

export class NumberLine extends Line {
  constructor(xRange = [-8, 8, 1], {
    color = COLORS.GREY_B, strokeWidth = 2, unitSize = 1, width = null,
    includeTicks = true, tickSize = 0.1, longerTickMultiple = 1.5,
    bigTickNumbers = [], includeNumbers = false, lineToNumberDirection = DOWN,
    lineToNumberBuff = MED_SMALL_BUFF, numDecimalPlaces = 0, numberFontSize = 24,
    numbersToExclude = null, ...style
  } = {}) {
    const [xMin, xMax, xStep = 1] = xRange;
    super(mul(RIGHT, xMin), mul(RIGHT, xMax), { color, strokeWidth, ...style });
    Object.assign(this, {
      xMin, xMax, xStep, tickSize, longerTickMultiple, bigTickNumbers,
      lineToNumberDirection, lineToNumberBuff, numDecimalPlaces, numbersToExclude,
    });
    if (width) this.setWidth(width);
    else this.scale(unitSize);
    this.center();
    if (includeTicks) this.addTicks();
    if (includeNumbers) this.addNumbers(null, { fontSize: numberFontSize });
  }

  getTickRange() {
    return arange(this.xMin, this.xMax + this.xStep, this.xStep).filter((x) => x <= this.xMax + 1e-9);
  }

  numberToPoint(x) {
    const start = this.points[0];
    const end = this.points[this.points.length - 1];
    return lerpPoint(start, end, (x - this.xMin) / (this.xMax - this.xMin));
  }

  pointToNumber(p) {
    const start = this.points[0];
    const v = sub(this.points[this.points.length - 1], start);
    const d = sub(p, start);
    return this.xMin + ((d[0] * v[0] + d[1] * v[1]) / (v[0] * v[0] + v[1] * v[1])) * (this.xMax - this.xMin);
  }

  n2p(x) { return this.numberToPoint(x); }
  p2n(p) { return this.pointToNumber(p); }

  getUnitSize() {
    return this.getLength() / (this.xMax - this.xMin);
  }

  getLength() {
    const s = this.points[0];
    const e = this.points[this.points.length - 1];
    return Math.hypot(e[0] - s[0], e[1] - s[1]);
  }

  getTick(x, size = this.tickSize) {
    const tick = new Line(mul(DOWN, size), mul(UP, size));
    tick.rotate(this.getAngle());
    tick.moveTo(this.numberToPoint(x));
    tick.setStroke(this.getStrokeColor(), this.strokeWidth, this.strokeOpacity);
    return tick;
  }

  addTicks() {
    this.ticks = new VGroup(...this.getTickRange().map((x) => {
      const big = this.bigTickNumbers.some((b) => Math.abs(b - x) < 1e-8);
      return this.getTick(x, big ? this.tickSize * this.longerTickMultiple : this.tickSize);
    }));
    this.add(this.ticks);
    return this;
  }

  getNumberMobject(x, { direction = this.lineToNumberDirection, buff = this.lineToNumberBuff, fontSize = 24, numDecimalPlaces = this.numDecimalPlaces } = {}) {
    const num = new DecimalNumber(x, { numDecimalPlaces, fontSize });
    num.nextTo(this.numberToPoint(x), direction, { buff });
    // Align on the digits, not the minus sign, under a horizontal line.
    if (x < 0 && direction[0] === 0) num.shift(mul(LEFT, num.at(0).getWidth() / 2));
    return num;
  }

  addNumbers(xValues = null, { excluding = this.numbersToExclude, ...options } = {}) {
    const xs = xValues ?? this.getTickRange();
    this.numbers = new VGroup(...xs.filter((x) => !excluding?.some((e) => Math.abs(e - x) < 1e-9)).map((x) => this.getNumberMobject(x, options)));
    this.add(this.numbers);
    return this.numbers;
  }
}

export class Axes extends VGroup {
  constructor({ xRange = [-8, 8, 1], yRange = [-4, 4, 1], axisConfig = {}, xAxisConfig = {}, yAxisConfig = {}, width = null, height = null, unitSize = 1, numSampledGraphPointsPerTick = 5 } = {}) {
    super();
    this.xRange = xRange;
    this.yRange = yRange;
    this.numSampledGraphPointsPerTick = numSampledGraphPointsPerTick;
    this.xAxis = Axes.createAxis(xRange, { unitSize, ...axisConfig, ...xAxisConfig }, width);
    this.yAxis = Axes.createAxis(yRange, { unitSize, lineToNumberDirection: LEFT, ...axisConfig, ...yAxisConfig }, height);
    this.yAxis.rotate(PI / 2, { aboutPoint: ORIGIN });
    this.axes = new VGroup(this.xAxis, this.yAxis);
    this.add(...this.axes.submobjects);
    this.center();
  }

  static createAxis(range, config, length) {
    const axis = new NumberLine(range, { ...config, width: length });
    axis.shift(mul(axis.n2p(0), -1));
    return axis;
  }

  coordsToPoint(x, y) {
    const origin = this.xAxis.numberToPoint(0);
    return add(origin, add(sub(this.xAxis.numberToPoint(x), origin), sub(this.yAxis.numberToPoint(y), origin)));
  }

  pointToCoords(p) {
    return [this.xAxis.pointToNumber(p), this.yAxis.pointToNumber(p)];
  }

  c2p(x, y) { return this.coordsToPoint(x, y); }
  p2c(p) { return this.pointToCoords(p); }
  getOrigin() { return this.c2p(0, 0); }

  getGraph(fn, { xRange = null, ...options } = {}) {
    const r = xRange ?? this.xRange;
    const tRange = [r[0], r[1], (r[2] ?? 1) / this.numSampledGraphPointsPerTick];
    const graph = new ParametricCurve((t) => this.c2p(t, fn(t)), { tRange, ...options });
    graph.underlyingFunction = fn;
    graph.xRange = r;
    return graph;
  }

  /** The point on a graph above x (manim's input_to_graph_point). */
  inputToGraphPoint(x, graph) {
    return this.c2p(x, graph.underlyingFunction(x));
  }

  addCoordinateLabels({ xValues = null, yValues = null, excluding = [0], fontSize = 24 } = {}) {
    this.coordinateLabels = new VGroup(
      this.xAxis.addNumbers(xValues, { excluding, fontSize }),
      this.yAxis.addNumbers(yValues, { excluding, fontSize, direction: LEFT }),
    );
    return this.coordinateLabels;
  }

  /** A TeX label beside the end of each axis (manim's get_axis_labels). */
  getAxisLabels(xLabel = "x", yLabel = "y", { fontSize = 36 } = {}) {
    const x = new Tex(xLabel, { fontSize });
    x.nextTo(this.xAxis.getEnd(), RIGHT);
    const y = new Tex(yLabel, { fontSize });
    y.nextTo(this.yAxis.getEnd(), UP);
    return new VGroup(x, y);
  }
}
