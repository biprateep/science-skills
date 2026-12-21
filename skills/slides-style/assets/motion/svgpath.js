// motion/svgpath.js: an SVG path "d" string -> manim's quadratic point list.
//
// Mirrors manimlib's VMobjectFromSVGPath.handle_commands: Move starts a new
// sub-path, Line and Close add a line (as a quadratic with its handle at the
// midpoint), Quadratic is kept, Cubic becomes two quadratics through
// get_quadratic_approximation_of_cubic, and a trailing "Z M" is trimmed.
// Coordinates stay in the path's own units; the caller transforms them.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import {
  TAU, add, midpoint, mul, pointsEqual, quadraticApproximationOfCubic,
  quadraticBezierPointsForArc, rotateVector, sub,
} from "./core.js";

const COMMAND = /([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)/g;

function tokenize(d) {
  const tokens = [];
  for (const match of d.matchAll(COMMAND)) {
    tokens.push(match[1] !== undefined ? match[1] : parseFloat(match[2]));
  }
  return tokens;
}

/** Builds a manim point list command by command, as VMobject does. */
class PathBuilder {
  constructor() {
    this.points = [];
    this.subpathStart = 0;
  }

  last() {
    return this.points[this.points.length - 1];
  }

  startNewPath(point) {
    if (this.points.length) {
      this.points.push([...this.last()], [...point]);
      this.subpathStart = this.points.length - 1;
    } else {
      this.points.push([...point]);
      this.subpathStart = 0;
    }
  }

  addLineTo(point, allowNull = true) {
    const last = this.last();
    if (!allowNull && pointsEqual(last, point)) return;
    this.points.push(midpoint(last, point), [...point]);
  }

  addQuadraticTo(handle, anchor, allowNull = true) {
    const last = this.last();
    if (!allowNull && pointsEqual(last, anchor)) return;
    let h = handle;
    if (pointsEqual(h, last)) h = midpoint(h, anchor);
    this.points.push([...h], [...anchor]);
  }

  addCubicTo(handle1, handle2, anchor) {
    const last = this.last();
    const quad = quadraticApproximationOfCubic(last, handle1, handle2, anchor);
    if (pointsEqual(quad[3], quad[4])) quad[3] = midpoint(quad[2], quad[3]);
    if (pointsEqual(quad[1], last)) quad[1] = midpoint(quad[1], quad[2]);
    this.points.push(...quad.slice(1).map((p) => [...p]));
  }

  closePath() {
    const start = this.points[this.subpathStart];
    if (pointsEqual(start, this.last())) return;
    this.addLineTo(start);
  }

  hasNewPathStarted() {
    const n = this.points.length;
    if (n === 0) return false;
    if (n === 1) return true;
    return pointsEqual(this.points[n - 3], this.points[n - 2]);
  }

  addArc(start, radii, rotation, largeArc, sweep, end) {
    // Endpoint parameterization -> centre and angles (SVG spec, F.6.5).
    let [rx, ry] = radii.map(Math.abs);
    if (rx === 0 || ry === 0) {
      this.addLineTo(end, false);
      return;
    }
    const phi = (rotation * Math.PI) / 180;
    const half = mul(sub(start, end), 0.5);
    const p = rotateVector(half, -phi);
    const lambda = (p[0] * p[0]) / (rx * rx) + (p[1] * p[1]) / (ry * ry);
    if (lambda > 1) {
      rx *= Math.sqrt(lambda);
      ry *= Math.sqrt(lambda);
    }
    const num = rx * rx * ry * ry - rx * rx * p[1] * p[1] - ry * ry * p[0] * p[0];
    const den = rx * rx * p[1] * p[1] + ry * ry * p[0] * p[0];
    const sign = largeArc === sweep ? -1 : 1;
    const coef = sign * Math.sqrt(Math.max(0, num / den));
    const cp = [(coef * rx * p[1]) / ry, (-coef * ry * p[0]) / rx];
    const center = add(rotateVector(cp, phi), mul(add(start, end), 0.5));
    const angle = (u, v) => Math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]);
    const v1 = [(p[0] - cp[0]) / rx, (p[1] - cp[1]) / ry];
    const v2 = [(-p[0] - cp[0]) / rx, (-p[1] - cp[1]) / ry];
    const theta1 = Math.atan2(v1[1], v1[0]);
    let delta = angle(v1, v2);
    if (!sweep && delta > 0) delta -= TAU;
    if (sweep && delta < 0) delta += TAU;
    const nComponents = Math.ceil((8 * Math.abs(delta)) / TAU);
    const unit = quadraticBezierPointsForArc(delta, Math.max(1, nComponents));
    const placed = unit.map((q) => {
      const r = rotateVector(q, theta1);
      return add(rotateVector([r[0] * rx, r[1] * ry], phi), center);
    });
    placed[placed.length - 1] = [...end];
    this.points.push(...placed.slice(1));
  }
}

/**
 * Converts an SVG path "d" string into manim's quadratic point list.
 *
 * @param {string} d The path data.
 * @returns {number[][]} [x, y] points in the path's own coordinates.
 */
export function svgPathToPoints(d) {
  const tokens = tokenize(d);
  const builder = new PathBuilder();
  let i = 0;
  let command = null;
  let current = [0, 0];
  let subpathOrigin = [0, 0];
  let lastControl = null;
  let lastCommand = null;
  const read = (n) => {
    const values = tokens.slice(i, i + n);
    i += n;
    return values;
  };
  while (i < tokens.length) {
    if (typeof tokens[i] === "string") {
      command = tokens[i];
      i += 1;
    } else if (command === "M") {
      command = "L";
    } else if (command === "m") {
      command = "l";
    }
    const rel = command === command.toLowerCase();
    const base = rel ? current : [0, 0];
    const abs = (x, y) => [base[0] + x, base[1] + y];
    switch (command.toUpperCase()) {
      case "M": {
        const [x, y] = read(2);
        current = abs(x, y);
        subpathOrigin = current;
        builder.startNewPath(current);
        lastControl = null;
        break;
      }
      case "L": {
        const [x, y] = read(2);
        current = abs(x, y);
        builder.addLineTo(current, false);
        lastControl = null;
        break;
      }
      case "H": {
        const [x] = read(1);
        current = [rel ? current[0] + x : x, current[1]];
        builder.addLineTo(current, false);
        lastControl = null;
        break;
      }
      case "V": {
        const [y] = read(1);
        current = [current[0], rel ? current[1] + y : y];
        builder.addLineTo(current, false);
        lastControl = null;
        break;
      }
      case "C": {
        const [x1, y1, x2, y2, x, y] = read(6);
        const h1 = abs(x1, y1);
        const h2 = abs(x2, y2);
        current = abs(x, y);
        builder.addCubicTo(h1, h2, current);
        lastControl = { kind: "C", point: h2 };
        break;
      }
      case "S": {
        const [x2, y2, x, y] = read(4);
        const h1 = lastControl && lastControl.kind === "C"
          ? sub(mul(current, 2), lastControl.point) : current;
        const h2 = abs(x2, y2);
        current = abs(x, y);
        builder.addCubicTo(h1, h2, current);
        lastControl = { kind: "C", point: h2 };
        break;
      }
      case "Q": {
        const [x1, y1, x, y] = read(4);
        const h = abs(x1, y1);
        current = abs(x, y);
        builder.addQuadraticTo(h, current, false);
        lastControl = { kind: "Q", point: h };
        break;
      }
      case "T": {
        const [x, y] = read(2);
        const h = lastControl && lastControl.kind === "Q"
          ? sub(mul(current, 2), lastControl.point) : current;
        current = abs(x, y);
        builder.addQuadraticTo(h, current, false);
        lastControl = { kind: "Q", point: h };
        break;
      }
      case "A": {
        const [rx, ry, rotation, large, sweep, x, y] = read(7);
        const end = abs(x, y);
        builder.addArc(current, [rx, ry], rotation, Boolean(large), Boolean(sweep), end);
        current = end;
        lastControl = null;
        break;
      }
      case "Z": {
        builder.closePath();
        current = subpathOrigin;
        lastControl = null;
        break;
      }
      default:
        throw new Error(`unsupported path command ${command}`);
    }
    lastCommand = command;
  }
  if (builder.hasNewPathStarted() && builder.points.length > 1) {
    builder.points.length -= 2;
  }
  void lastCommand;
  return builder.points;
}
