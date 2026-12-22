// motion/core.js: the numerical core, ported from 3b1b's manim (manimgl).
//
// Every function here mirrors a manimlib function of the same name (in
// camelCase) and is tested against fixtures generated from manimlib itself
// (tests/fixtures/manim_reference.json). Points are [x, y] arrays in manim
// units; a path is manim's quadratic-Bezier point list: anchor, handle,
// anchor, handle, ..., anchor, with a sub-path break marked by a handle that
// sits exactly on the anchor before it.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

export const FRAME_HEIGHT = 8;
export const FRAME_WIDTH = (FRAME_HEIGHT * 16) / 9;
export const PIXELS_PER_UNIT = 1080 / FRAME_HEIGHT;
export const SMALL_BUFF = 0.1;
export const MED_SMALL_BUFF = 0.25;
export const MED_LARGE_BUFF = 0.5;
export const LARGE_BUFF = 1.0;
export const DEFAULT_MOBJECT_TO_EDGE_BUFF = 0.5;
export const DEFAULT_MOBJECT_TO_MOBJECT_BUFF = 0.25;
export const DEFAULT_STROKE_WIDTH = 4.0;
export const TOLERANCE_FOR_POINT_EQUALITY = 1e-8;
export const PI = Math.PI;
export const TAU = 2 * Math.PI;
export const DEG = TAU / 360;

export const ORIGIN = [0, 0];
export const UP = [0, 1];
export const DOWN = [0, -1];
export const RIGHT = [1, 0];
export const LEFT = [-1, 0];
export const UL = [-1, 1];
export const UR = [1, 1];
export const DL = [-1, -1];
export const DR = [1, -1];

// manim's palette (manimlib/default_config.yml).
export const COLORS = {
  BLUE_E: "#1C758A", BLUE_D: "#29ABCA", BLUE_C: "#58C4DD", BLUE_B: "#9CDCEB", BLUE_A: "#C7E9F1",
  TEAL_E: "#49A88F", TEAL_D: "#55C1A7", TEAL_C: "#5CD0B3", TEAL_B: "#76DDC0", TEAL_A: "#ACEAD7",
  GREEN_E: "#699C52", GREEN_D: "#77B05D", GREEN_C: "#83C167", GREEN_B: "#A6CF8C", GREEN_A: "#C9E2AE",
  YELLOW_E: "#E8C11C", YELLOW_D: "#F4D345", YELLOW_C: "#FFFF00", YELLOW_B: "#FFEA94", YELLOW_A: "#FFF1B6",
  GOLD_E: "#C78D46", GOLD_D: "#E1A158", GOLD_C: "#F0AC5F", GOLD_B: "#F9B775", GOLD_A: "#F7C797",
  RED_E: "#CF5044", RED_D: "#E65A4C", RED_C: "#FC6255", RED_B: "#FF8080", RED_A: "#F7A1A3",
  MAROON_E: "#94424F", MAROON_D: "#A24D61", MAROON_C: "#C55F73", MAROON_B: "#EC92AB", MAROON_A: "#ECABC1",
  PURPLE_E: "#644172", PURPLE_D: "#715582", PURPLE_C: "#9A72AC", PURPLE_B: "#B189C6", PURPLE_A: "#CAA3E8",
  GREY_E: "#222222", GREY_D: "#444444", GREY_C: "#888888", GREY_B: "#BBBBBB", GREY_A: "#DDDDDD",
  WHITE: "#FFFFFF", BLACK: "#000000", PINK: "#D147BD", LIGHT_PINK: "#DC75CD",
  ORANGE: "#FF862F", GREY_BROWN: "#736357",
};
for (const hue of ["BLUE", "TEAL", "GREEN", "YELLOW", "GOLD", "RED", "MAROON", "PURPLE", "GREY"]) {
  COLORS[hue] = COLORS[`${hue}_C`];
}

// ---------------------------------------------------------------------------
// Vectors.
// ---------------------------------------------------------------------------

export const add = (a, b) => [a[0] + b[0], a[1] + b[1]];
export const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
export const mul = (a, s) => [a[0] * s, a[1] * s];
export const lerp = (a, b, t) => a + (b - a) * t;
export const lerpPoint = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
export const midpoint = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
export const norm = (a) => Math.hypot(a[0], a[1]);
export const cross2d = (a, b) => a[0] * b[1] - a[1] * b[0];
export const clip = (x, lo, hi) => Math.min(Math.max(x, lo), hi);

export function rotateVector(v, angle) {
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  return [c * v[0] - s * v[1], s * v[0] + c * v[1]];
}

export const angleOfVector = (v) => Math.atan2(v[1], v[0]);

export function pointsEqual(p0, p1, tolerance = TOLERANCE_FOR_POINT_EQUALITY) {
  return Math.abs(p1[0] - p0[0]) < tolerance && Math.abs(p1[1] - p0[1]) < tolerance;
}

// ---------------------------------------------------------------------------
// Interpolation helpers (utils/bezier.py).
// ---------------------------------------------------------------------------

function choose(n, k) {
  let result = 1;
  for (let i = 1; i <= k; i++) result = (result * (n - k + i)) / i;
  return result;
}

/** bezier(points)(t), for numbers or [x, y] points. */
export function bezier(points) {
  const n = points.length - 1;
  return (t) => {
    if (typeof points[0] === "number") {
      let total = 0;
      points.forEach((p, k) => {
        total += (1 - t) ** (n - k) * t ** k * choose(n, k) * p;
      });
      return total;
    }
    const total = [0, 0];
    points.forEach((p, k) => {
      const w = (1 - t) ** (n - k) * t ** k * choose(n, k);
      total[0] += w * p[0];
      total[1] += w * p[1];
    });
    return total;
  };
}

/** integer_interpolate: alpha in [0, 1] -> (integer, residue). */
export function integerInterpolate(start, end, alpha) {
  if (alpha >= 1) return [end - 1, 1.0];
  if (alpha <= 0) return [start, 0];
  const value = Math.trunc(start + (end - start) * alpha);
  const scaled = (end - start) * alpha;
  const residue = scaled - Math.floor(scaled);
  return [value, residue];
}

/** partial_quadratic_bezier_points: the piece of a quadratic on [a, b]. */
export function partialQuadraticBezierPoints(points, a, b) {
  if (a === 1) return [points[2], points[2], points[2]];
  const curve = (t) => [
    points[0][0] * (1 - t) * (1 - t) + 2 * points[1][0] * t * (1 - t) + points[2][0] * t * t,
    points[0][1] * (1 - t) * (1 - t) + 2 * points[1][1] * t * (1 - t) + points[2][1] * t * t,
  ];
  const h0 = a > 0 ? curve(a) : points[0];
  const h2 = b < 1 ? curve(b) : points[2];
  const h1Prime = lerpPoint(points[1], points[2], a);
  const endProp = (b - a) / (1 - a);
  const h1 = lerpPoint(h0, h1Prime, endProp);
  return [h0, h1, h2];
}

/** quadratic_bezier_points_for_arc: an arc of the unit circle from angle 0. */
export function quadraticBezierPointsForArc(angle, nComponents = 8) {
  const nPoints = 2 * nComponents + 1;
  const theta = angle / nComponents;
  const points = [];
  for (let i = 0; i < nPoints; i++) {
    const a = (angle * i) / (nPoints - 1);
    let p = [Math.cos(a), Math.sin(a)];
    if (i % 2 === 1) p = mul(p, 1 / Math.cos(theta / 2));
    points.push(p);
  }
  return points;
}

/** find_intersection (2D): where line p0 + t v0 meets line p1 + s v1. */
export function findIntersection(p0, v0, p1, v1, threshold = 1e-5) {
  const numer = cross2d(v1, sub(p1, p0));
  let denom = cross2d(v1, v0);
  if (Math.abs(denom) < threshold) denom = Infinity;
  const ratio = numer / denom;
  return add(p0, mul(v0, ratio));
}

/**
 * get_quadratic_approximation_of_cubic: two quadratics for one cubic,
 * returned as five points [a0, i0, mid, i1, a1], split at an inflection
 * point when the cubic has one inside (0, 1).
 */
export function quadraticApproximationOfCubic(a0, h0, h1, a1) {
  const T0 = sub(h0, a0);
  const T1 = sub(a1, h1);
  const p = sub(h0, a0);
  const q = [h1[0] - 2 * h0[0] + a0[0], h1[1] - 2 * h0[1] + a0[1]];
  const r = [a1[0] - 3 * h1[0] + 3 * h0[0] - a0[0], a1[1] - 3 * h1[1] + 3 * h0[1] - a0[1]];
  const a = cross2d(q, r);
  const b = cross2d(p, r);
  const c = cross2d(p, q);
  const disc = b * b - 4 * a * c;
  const hasInflection = disc > 0;
  const sqrtDisc = Math.sqrt(Math.abs(disc));
  const roots = [-1, 1].map((sign) => {
    if (a === 0 && b === 0) return 0;
    if (a === 0) return -c / b;
    return (-b + sign * sqrtDisc) / (2 * a);
  });
  let tMid = 0.5;
  if (hasInflection && roots[0] > 0 && roots[0] < 1) tMid = roots[0];
  if (hasInflection && roots[1] > 0 && roots[1] < 1) tMid = roots[1];
  const mid = bezier([a0, h0, h1, a1])(tMid);
  const Tm = bezier([sub(h0, a0), sub(h1, h0), sub(a1, h1)])(tMid);
  const i0 = findIntersection(a0, T0, mid, Tm);
  const i1 = findIntersection(a1, T1, mid, Tm);
  return [a0, i0, mid, i1, a1];
}

// ---------------------------------------------------------------------------
// Paths (mobject/types/vectorized_mobject.py).
// ---------------------------------------------------------------------------

/** Indices of the last anchor of every sub-path. */
export function subpathEndIndices(points) {
  const atol = 1e-4;
  const ends = [];
  for (let i = 0; i + 2 < points.length; i += 2) {
    const a0 = points[i];
    const h = points[i + 1];
    const a1 = points[i + 2];
    const isEnd = a0[0] === h[0] && a0[1] === h[1] &&
      (Math.abs(h[0] - a1[0]) > atol || Math.abs(h[1] - a1[1]) > atol);
    if (isEnd) ends.push(i);
  }
  ends.push(points.length - 1);
  return ends;
}

/** The sub-paths of a point list, each an odd-length point list. */
export function getSubpaths(points) {
  if (points.length === 0) return [];
  const ends = subpathEndIndices(points);
  const starts = [0, ...ends.slice(0, -1).map((e) => e + 2)];
  return starts.map((s, k) => points.slice(s, ends[k] + 1));
}

function indexWithinGroup(counts) {
  const out = [];
  for (const c of counts) for (let i = 0; i < c; i++) out.push(i);
  return out;
}

/**
 * insert_n_curves_to_point_list: the same path traced by n more curves,
 * cutting the curves whose pieces would otherwise be longest. Ties between
 * equal pieces go to the later curve, as numpy's argpartition resolves them.
 */
export function insertNCurvesToPointList(n, points) {
  if (points.length === 1) return Array.from({ length: 2 * n + 1 }, () => [...points[0]]);
  if (n === 0) return points.map((p) => [...p]);
  const nCurves = (points.length - 1) / 2;
  const lengths = [];
  for (let i = 0; i < nCurves; i++) {
    const a0 = points[2 * i];
    const h = points[2 * i + 1];
    const a1 = points[2 * i + 2];
    lengths.push(norm(sub(h, a0)) < TOLERANCE_FOR_POINT_EQUALITY ? 0 : norm(sub(a1, a0)));
  }
  const total = lengths.reduce((s, x) => s + x, 0);
  if (total === 0) {
    return [...Array.from({ length: 2 * n }, () => [...points[0]]), ...points.map((p) => [...p])];
  }
  const caps = lengths.map((len) => Math.trunc(((nCurves + n) * len) / total));
  const candidates = [];
  caps.forEach((cap, curve) => {
    for (let k = 0; k < cap; k++) candidates.push(curve);
  });
  const within = indexWithinGroup(caps);
  const pieces = candidates.map((curve, j) => ({ j, value: lengths[curve] / (within[j] + 1) }));
  // Equal in exact arithmetic (a circle's chords) means equal here: float
  // noise must not decide, the later piece wins as in numpy.
  const same = (x, y) => Math.abs(x - y) <= 1e-9 * Math.max(Math.abs(x), Math.abs(y));
  pieces.sort((x, y) => (same(x.value, y.value) ? y.j - x.j : y.value - x.value));
  const counts = lengths.map(() => 1);
  for (const piece of pieces.slice(0, n)) counts[candidates[piece.j]] += 1;

  const out = [];
  counts.forEach((count, curve) => {
    const a0 = points[2 * curve];
    const h = points[2 * curve + 1];
    const a1 = points[2 * curve + 2];
    const width = 1 / count;
    for (let k = 0; k < count; k++) {
      const lower = width * k;
      const first = lerpPoint(a0, h, lower);
      const second = lerpPoint(h, a1, lower);
      const anchor = lerpPoint(first, second, lower);
      out.push(anchor, add(anchor, mul(sub(second, first), width)));
    }
  });
  out.push([...points[points.length - 1]]);
  return out;
}

function polylineLength(points) {
  let total = 0;
  for (let i = 1; i < points.length; i++) total += norm(sub(points[i], points[i - 1]));
  return total;
}

/**
 * align_points for two point lists: both come back with the same number of
 * points and sub-paths, ready to interpolate. Returns [points1, points2].
 * centers are the mobjects' centers, used when one side has no points.
 */
export function alignPointLists(points1, points2, center1 = ORIGIN, center2 = ORIGIN) {
  if (points1.length === points2.length) return [points1, points2];
  let p1 = points1.length ? points1 : [[...center1]];
  let p2 = points2.length ? points2 : [[...center2]];
  if (p1.length === p2.length) return [p1, p2];
  const sortByLength = (subpaths) =>
    subpaths
      .map((sp, i) => ({ sp, i, len: polylineLength(sp) }))
      .sort((x, y) => (y.len - x.len) || (x.i - y.i))
      .map((x) => x.sp);
  const subpaths1 = sortByLength(getSubpaths(p1));
  const subpaths2 = sortByLength(getSubpaths(p2));
  const nSubpaths = Math.max(subpaths1.length, subpaths2.length);
  const nth = (list, k) => (k >= list.length ? [...list[0].slice(0, -1), ...[...list[0]].reverse()] : list[k]);
  const new1 = [];
  const new2 = [];
  for (let k = 0; k < nSubpaths; k++) {
    let sp1 = nth(subpaths1, k);
    let sp2 = nth(subpaths2, k);
    const diff1 = Math.max(0, Math.floor((sp2.length - sp1.length) / 2));
    const diff2 = Math.max(0, Math.floor((sp1.length - sp2.length) / 2));
    sp1 = insertNCurvesToPointList(diff1, sp1);
    sp2 = insertNCurvesToPointList(diff2, sp2);
    if (k > 0) {
      new1.push([...new1[new1.length - 1]]);
      new2.push([...new2[new2.length - 1]]);
    }
    new1.push(...sp1);
    new2.push(...sp2);
  }
  return [new1, new2];
}

/** pointwise_become_partial on a point list: the stretch [a, b] of the path. */
export function partialPoints(points, a, b) {
  if (a <= 0 && b >= 1) return points.map((p) => [...p]);
  const nCurves = Math.floor(points.length / 2);
  if (nCurves === 0) return points.map((p) => [...p]);
  const [lowerIndex, lowerResidue] = integerInterpolate(0, nCurves, a);
  const [upperIndex, upperResidue] = integerInterpolate(0, nCurves, b);
  const i1 = 2 * lowerIndex;
  const i2 = 2 * lowerIndex + 3;
  const i3 = 2 * upperIndex;
  const i4 = 2 * upperIndex + 3;
  const out = points.map((p) => [...p]);
  const fill = (from, to, value) => {
    for (let i = from; i < Math.min(to, out.length); i++) out[i] = [...value];
  };
  if (lowerIndex === upperIndex) {
    const tup = partialQuadraticBezierPoints(points.slice(i1, i2), lowerResidue, upperResidue);
    fill(0, i1, tup[0]);
    for (let k = 0; k < 3; k++) out[i1 + k] = tup[k];
    fill(i4, out.length, tup[2]);
  } else {
    const low = partialQuadraticBezierPoints(points.slice(i1, i2), lowerResidue, 1);
    const high = partialQuadraticBezierPoints(points.slice(i3, i4), 0, upperResidue);
    fill(0, i1, low[0]);
    for (let k = 0; k < 3; k++) out[i1 + k] = low[k];
    for (let k = 0; k < 3; k++) out[i3 + k] = high[k];
    fill(i4, out.length, high[2]);
  }
  return out;
}

// ---------------------------------------------------------------------------
// Paths for moving points (utils/paths.py).
// ---------------------------------------------------------------------------

const STRAIGHT_PATH_THRESHOLD = 0.01;

export function straightPath(start, end, alpha) {
  return start.map((p, i) => lerpPoint(p, end[i], alpha));
}

/** path_along_arc: points travel along circular arcs of the given angle. */
export function pathAlongArc(arcAngle) {
  if (Math.abs(arcAngle) < STRAIGHT_PATH_THRESHOLD) return straightPath;
  return (start, end, alpha) =>
    start.map((s, i) => {
      const e = end[i];
      const half = mul(sub(e, s), 0.5);
      // cross(OUT, v) = [-v.y, v.x]
      const adjust = mul([-half[1], half[0]], 1 / Math.tan(arcAngle / 2));
      const center = add(add(s, half), adjust);
      const cToStart = sub(s, center);
      const cToPerp = [-cToStart[1], cToStart[0]];
      const theta = alpha * arcAngle;
      return add(center, add(mul(cToStart, Math.cos(theta)), mul(cToPerp, Math.sin(theta))));
    });
}

// ---------------------------------------------------------------------------
// Rate functions (utils/rate_functions.py).
// ---------------------------------------------------------------------------

export const linear = (t) => t;
export function smooth(t) {
  const s = 1 - t;
  return t ** 3 * (10 * s * s + 5 * s * t + t * t);
}
export const rushInto = (t) => 2 * smooth(0.5 * t);
export const rushFrom = (t) => 2 * smooth(0.5 * (t + 1)) - 1;
export const slowInto = (t) => Math.sqrt(1 - (1 - t) * (1 - t));
export const doubleSmooth = (t) => (t < 0.5 ? 0.5 * smooth(2 * t) : 0.5 * (1 + smooth(2 * t - 1)));
export function thereAndBack(t) {
  return smooth(t < 0.5 ? 2 * t : 2 * (1 - t));
}
export function thereAndBackWithPause(t, pauseRatio = 1 / 3) {
  const a = 2 / (1 - pauseRatio);
  if (t < 0.5 - pauseRatio / 2) return smooth(a * t);
  if (t < 0.5 + pauseRatio / 2) return 1;
  return smooth(a - a * t);
}
export const runningStart = (t, pullFactor = -0.5) => bezier([0, 0, pullFactor, pullFactor, 1, 1, 1])(t);
export const overshoot = (t, pullFactor = 1.5) => bezier([0, 0, pullFactor, pullFactor, 1, 1])(t);
export const notQuiteThere = (func = smooth, proportion = 0.7) => (t) => proportion * func(t);
export const wiggle = (t, wiggles = 2) => thereAndBack(t) * Math.sin(wiggles * Math.PI * t);
export function squishRateFunc(func, a = 0.4, b = 0.6) {
  return (t) => {
    if (a === b) return a;
    if (t < a) return func(0);
    if (t > b) return func(1);
    return func((t - a) / (b - a));
  };
}
export const lingering = (t) => squishRateFunc((x) => x, 0, 0.8)(t);
export const exponentialDecay = (t, halfLife = 0.1) => 1 - Math.exp(-t / halfLife);

export const RATE_FUNCTIONS = {
  linear, smooth, rush_into: rushInto, rush_from: rushFrom, slow_into: slowInto,
  double_smooth: doubleSmooth, there_and_back: thereAndBack,
  there_and_back_with_pause: (t) => thereAndBackWithPause(t), running_start: (t) => runningStart(t),
  overshoot: (t) => overshoot(t), wiggle: (t) => wiggle(t), lingering,
  exponential_decay: (t) => exponentialDecay(t),
};

// ---------------------------------------------------------------------------
// Timing (animation/animation.py, animation/composition.py).
// ---------------------------------------------------------------------------

/** Animation.get_sub_alpha: the eased progress of part `index` of `n`. */
export function getSubAlpha(alpha, index, n, lagRatio, rateFunc) {
  const fullLength = (n - 1) * lagRatio + 1;
  const value = alpha * fullLength;
  const lower = index * lagRatio;
  return rateFunc(clip(value - lower, 0, 1));
}

/** AnimationGroup.build_animations_with_timings: [start, end] per part. */
export function buildTimings(runTimes, lagRatio) {
  const timings = [];
  let current = 0;
  for (const runTime of runTimes) {
    const start = current;
    const end = start + runTime;
    timings.push([start, end]);
    current = lerp(start, end, lagRatio);
  }
  return timings;
}

/** Write's defaults: [run_time, lag_ratio] for a family of n glyphs. */
export function writeDefaults(familySize) {
  return [familySize < 15 ? 1 : 2, Math.min(4.0 / (familySize + 1.0), 0.2)];
}

// ---------------------------------------------------------------------------
// Matching (animation/transform_matching_parts.py).
// ---------------------------------------------------------------------------

/**
 * difflib.SequenceMatcher.find_longest_match for short symbol lists (no
 * junk heuristics): the longest common run, earliest in a, then in b.
 */
export function findLongestMatch(a, b) {
  let best = [0, 0, 0];
  let lengths = new Map();
  for (let i = 0; i < a.length; i++) {
    const next = new Map();
    for (let j = 0; j < b.length; j++) {
      if (a[i] !== b[j]) continue;
      const k = (lengths.get(j - 1) || 0) + 1;
      next.set(j, k);
      if (k > best[2]) best = [i - k + 1, j - k + 1, k];
    }
    lengths = next;
  }
  return best;
}

/**
 * TransformMatchingStrings.matching_blocks on symbol lists: repeatedly take
 * the longest common run and blank it out. Returns [i, j, size] triples.
 */
export function matchingBlocks(symbols1, symbols2) {
  const s1 = [...symbols1];
  const s2 = [...symbols2];
  const blocks = [];
  for (;;) {
    const [i, j, size] = findLongestMatch(s1, s2);
    if (size === 0) break;
    blocks.push([i, j, size]);
    for (let k = 0; k < size; k++) {
      s1[i + k] = "\u0000Null1";
      s2[j + k] = "\u0000Null2";
    }
  }
  return blocks;
}

// ---------------------------------------------------------------------------
// Colours.
// ---------------------------------------------------------------------------

/** "#RRGGBB" (or a COLORS name) -> [r, g, b] in 0..1. */
export function colorToRgb(color) {
  const hex = (COLORS[color] || color).replace("#", "");
  const full = hex.length === 3 ? hex.split("").map((c) => c + c).join("") : hex;
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255);
}

export function rgbToHex(rgb) {
  return `#${rgb.map((v) => Math.round(clip(v, 0, 1) * 255).toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}

export function interpolateColor(c1, c2, alpha) {
  const a = colorToRgb(c1);
  const b = colorToRgb(c2);
  return rgbToHex(a.map((v, i) => lerp(v, b[i], alpha)));
}
