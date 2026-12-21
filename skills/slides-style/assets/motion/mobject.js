// motion/mobject.js: manim's Mobject, VMobject and VGroup, in 2D.
//
// Geometry and alignment follow manimlib/mobject/mobject.py and
// mobject/types/vectorized_mobject.py: a bounding box spans every point
// (handles included), transforms act about the bounding-box centre unless a
// point or edge is given, and two mobjects are made interpolable by
// align_family then align_points. Style is held per mobject (stroke colour,
// opacity and width; fill colour and opacity), with an optional per-point
// stroke-width profile for tapered strokes.
//
// Ported from https://github.com/3b1b/manim (commit fafa083, MIT License,
// Copyright (c) 2020-2026 3Blue1Brown LLC).

import {
  COLORS, DEFAULT_MOBJECT_TO_EDGE_BUFF, DEFAULT_MOBJECT_TO_MOBJECT_BUFF,
  DEFAULT_STROKE_WIDTH, FRAME_HEIGHT, FRAME_WIDTH, ORIGIN, RIGHT,
  add, alignPointLists, colorToRgb, getSubpaths, insertNCurvesToPointList, lerp,
  lerpPoint, mul, partialPoints, rgbToHex, straightPath, sub,
} from "./core.js";

let nextId = 1;
const sign = (x) => (x > 0 ? 1 : x < 0 ? -1 : 0);

export class Mobject {
  constructor() {
    this.id = nextId++;
    this.points = [];
    this.submobjects = [];
    this.updaters = [];
    this.target = null;
    this.savedState = null;
  }

  // -- Family ---------------------------------------------------------------

  getFamily() {
    const out = [this];
    for (const sm of this.submobjects) out.push(...sm.getFamily());
    return out;
  }

  familyMembersWithPoints() {
    return this.getFamily().filter((m) => m.points.length > 0);
  }

  hasPoints() {
    return this.points.length > 0;
  }

  add(...mobjects) {
    for (const m of mobjects) {
      if (m === this) throw new Error("a mobject cannot contain itself");
      this.submobjects = this.submobjects.filter((s) => s !== m);
      this.submobjects.push(m);
    }
    return this;
  }

  remove(...mobjects) {
    this.submobjects = this.submobjects.filter((s) => !mobjects.includes(s));
    return this;
  }

  get length() {
    return this.submobjects.length;
  }

  at(index) {
    return this.submobjects[index < 0 ? this.submobjects.length + index : index];
  }

  /** A new mobject of the same class with the same points, style and family. */
  copy() {
    const clone = Object.create(Object.getPrototypeOf(this));
    Object.assign(clone, this);
    clone.id = nextId++;
    clone.points = this.points.map((p) => [...p]);
    clone.submobjects = this.submobjects.map((s) => s.copy());
    clone.updaters = [...this.updaters];
    clone.target = null;
    clone.savedState = null;
    this.copyStyleInto(clone);
    return clone;
  }

  copyStyleInto(clone) {
    void clone;
  }

  // -- Points and bounding box ---------------------------------------------

  getAllPoints() {
    return this.getFamily().flatMap((m) => m.points);
  }

  getBoundingBox() {
    const pts = this.getAllPoints();
    if (pts.length === 0) return [[0, 0], [0, 0], [0, 0]];
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const [x, y] of pts) {
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    }
    return [[minX, minY], [(minX + maxX) / 2, (minY + maxY) / 2], [maxX, maxY]];
  }

  getBoundingBoxPoint(direction) {
    const bb = this.getBoundingBox();
    return [0, 1].map((dim) => bb[sign(direction[dim]) + 1][dim]);
  }

  getCenter() {
    return this.getBoundingBox()[1];
  }

  getCorner(direction) {
    return this.getBoundingBoxPoint(direction);
  }

  getTop() { return this.getBoundingBoxPoint([0, 1]); }
  getBottom() { return this.getBoundingBoxPoint([0, -1]); }
  getLeft() { return this.getBoundingBoxPoint([-1, 0]); }
  getRight() { return this.getBoundingBoxPoint([1, 0]); }

  lengthOverDim(dim) {
    const bb = this.getBoundingBox();
    return bb[2][dim] - bb[0][dim];
  }

  getWidth() { return this.lengthOverDim(0); }
  getHeight() { return this.lengthOverDim(1); }

  getStart() { return this.familyMembersWithPoints()[0]?.points[0] ?? this.getCenter(); }
  getEnd() {
    const fam = this.familyMembersWithPoints();
    const last = fam[fam.length - 1];
    return last ? last.points[last.points.length - 1] : this.getCenter();
  }

  // -- Transformations -----------------------------------------------------

  applyPointsFunction(func, { aboutPoint = null, aboutEdge = ORIGIN } = {}) {
    let about = aboutPoint;
    if (about === null && aboutEdge !== null) about = this.getBoundingBoxPoint(aboutEdge);
    for (const mob of this.getFamily()) {
      if (!mob.points.length) continue;
      mob.points = about === null
        ? mob.points.map((p) => func(p))
        : mob.points.map((p) => add(func(sub(p, about)), about));
    }
    return this;
  }

  shift(vector) {
    return this.applyPointsFunction((p) => add(p, vector), { aboutEdge: null });
  }

  scale(factor, { aboutPoint = null, aboutEdge = ORIGIN } = {}) {
    const f = Array.isArray(factor)
      ? factor.map((x) => Math.max(x, 1e-8))
      : [Math.max(factor, 1e-8), Math.max(factor, 1e-8)];
    return this.applyPointsFunction((p) => [p[0] * f[0], p[1] * f[1]], { aboutPoint, aboutEdge });
  }

  stretch(factor, dim, options = {}) {
    return this.applyPointsFunction((p) => {
      const q = [...p];
      q[dim] *= factor;
      return q;
    }, options);
  }

  rotate(angle, { aboutPoint = null, aboutEdge = ORIGIN } = {}) {
    const c = Math.cos(angle);
    const s = Math.sin(angle);
    return this.applyPointsFunction((p) => [c * p[0] - s * p[1], s * p[0] + c * p[1]], { aboutPoint, aboutEdge });
  }

  flip(axis = [0, 1]) {
    // Rotation by pi about an in-plane axis: a reflection across it.
    return axis[0] === 0 ? this.stretch(-1, 0) : this.stretch(-1, 1);
  }

  rescaleToFit(length, dim, stretch = false, options = {}) {
    const old = this.lengthOverDim(dim);
    if (old === 0) return this;
    return stretch ? this.stretch(length / old, dim, options) : this.scale(length / old, options);
  }

  setWidth(width, stretch = false, options = {}) { return this.rescaleToFit(width, 0, stretch, options); }
  setHeight(height, stretch = false, options = {}) { return this.rescaleToFit(height, 1, stretch, options); }

  setShape(width = null, height = null) {
    if (width !== null) this.setWidth(width, true);
    if (height !== null) this.setHeight(height, true);
    return this;
  }

  setMaxWidth(max) { return this.getWidth() > max ? this.setWidth(max) : this; }
  setMaxHeight(max) { return this.getHeight() > max ? this.setHeight(max) : this; }

  moveTo(pointOrMobject, { alignedEdge = ORIGIN, coorMask = [1, 1] } = {}) {
    const target = pointOrMobject instanceof Mobject
      ? pointOrMobject.getBoundingBoxPoint(alignedEdge) : pointOrMobject;
    const point = this.getBoundingBoxPoint(alignedEdge);
    return this.shift([(target[0] - point[0]) * coorMask[0], (target[1] - point[1]) * coorMask[1]]);
  }

  center() {
    return this.moveTo(ORIGIN);
  }

  setX(x, direction = ORIGIN) {
    return this.shift([x - this.getBoundingBoxPoint(direction)[0], 0]);
  }

  setY(y, direction = ORIGIN) {
    return this.shift([0, y - this.getBoundingBoxPoint(direction)[1]]);
  }

  nextTo(mobjectOrPoint, direction = RIGHT, { buff = DEFAULT_MOBJECT_TO_MOBJECT_BUFF, alignedEdge = ORIGIN, coorMask = [1, 1] } = {}) {
    const targetPoint = mobjectOrPoint instanceof Mobject
      ? mobjectOrPoint.getBoundingBoxPoint(add(alignedEdge, direction)) : mobjectOrPoint;
    const pointToAlign = this.getBoundingBoxPoint(sub(alignedEdge, direction));
    const shift = add(sub(targetPoint, pointToAlign), mul(direction, buff));
    return this.shift([shift[0] * coorMask[0], shift[1] * coorMask[1]]);
  }

  alignTo(mobjectOrPoint, direction = ORIGIN) {
    const point = mobjectOrPoint instanceof Mobject
      ? mobjectOrPoint.getBoundingBoxPoint(direction) : mobjectOrPoint;
    if (direction[0] !== 0) this.setX(point[0], direction);
    if (direction[1] !== 0) this.setY(point[1], direction);
    return this;
  }

  alignOnBorder(direction, buff = DEFAULT_MOBJECT_TO_EDGE_BUFF) {
    const target = [sign(direction[0]) * FRAME_WIDTH / 2, sign(direction[1]) * FRAME_HEIGHT / 2];
    const point = this.getBoundingBoxPoint(direction);
    const shift = sub(sub(target, point), mul(direction, buff));
    return this.shift([shift[0] * Math.abs(sign(direction[0])), shift[1] * Math.abs(sign(direction[1]))]);
  }

  toEdge(edge = [-1, 0], buff = DEFAULT_MOBJECT_TO_EDGE_BUFF) { return this.alignOnBorder(edge, buff); }
  toCorner(corner = [-1, -1], buff = DEFAULT_MOBJECT_TO_EDGE_BUFF) { return this.alignOnBorder(corner, buff); }

  arrange(direction = RIGHT, { center = true, ...options } = {}) {
    for (let i = 1; i < this.submobjects.length; i++) {
      this.submobjects[i].nextTo(this.submobjects[i - 1], direction, options);
    }
    if (center) this.center();
    return this;
  }

  arrangeInGrid(nRows = null, nCols = null, { buff = null, hBuff = null, vBuff = null } = {}) {
    const n = this.submobjects.length;
    let rows = nRows;
    let cols = nCols;
    if (rows === null && cols === null) cols = Math.ceil(Math.sqrt(n));
    if (rows === null) rows = Math.ceil(n / cols);
    if (cols === null) cols = Math.ceil(n / rows);
    const hb = hBuff ?? buff ?? 0.25;
    const vb = vBuff ?? buff ?? 0.25;
    const w = Math.max(...this.submobjects.map((m) => m.getWidth()));
    const h = Math.max(...this.submobjects.map((m) => m.getHeight()));
    this.submobjects.forEach((m, i) => {
      const r = Math.floor(i / cols);
      const c = i % cols;
      m.moveTo([c * (w + hb), -r * (h + vb)]);
    });
    void rows;
    return this.center();
  }

  replace(mobject, dimToMatch = 0, stretch = false) {
    if (!mobject.getAllPoints().length) return this.scale(0);
    if (stretch) {
      this.rescaleToFit(mobject.lengthOverDim(0), 0, true);
      this.rescaleToFit(mobject.lengthOverDim(1), 1, true);
    } else {
      this.rescaleToFit(mobject.lengthOverDim(dimToMatch), dimToMatch, false);
    }
    return this.shift(sub(mobject.getCenter(), this.getCenter()));
  }

  // -- State ---------------------------------------------------------------

  saveState() {
    this.savedState = this.copy();
    return this;
  }

  restore() {
    if (!this.savedState) throw new Error("restore() without saveState()");
    return this.become(this.savedState);
  }

  /** Makes this mobject's family identical in points and style to another's. */
  become(mobject) {
    const other = mobject.copy();
    this.alignFamily(other);
    const fam1 = this.getFamily();
    const fam2 = other.getFamily();
    fam1.forEach((m, i) => {
      m.points = fam2[i].points.map((p) => [...p]);
      fam2[i].copyStyleInto(m);
    });
    return this;
  }

  /** Draws this family in the default frame, unmoved by the camera (manim's fix_in_frame). */
  fixInFrame() {
    for (const m of this.getFamily()) m.fixedInFrame = true;
    return this;
  }

  generateTarget() {
    this.target = this.copy();
    return this.target;
  }

  /** mob.animate.shift(...).setColor(...): see animation.js. */
  get animate() {
    if (!Mobject.animationBuilder) throw new Error("import animation.js to use .animate");
    return Mobject.animationBuilder(this);
  }

  hasSameShapeAs(mobject) {
    const normalize = (m) => {
      const c = m.getCenter();
      const h = m.getHeight() || 1;
      return m.getAllPoints().map((p) => mul(sub(p, c), 1 / h));
    };
    const p1 = normalize(this);
    const p2 = normalize(mobject);
    if (p1.length !== p2.length) return false;
    const atol = this.getWidth() * 1e-2;
    return p1.every((p, i) => Math.abs(p[0] - p2[i][0]) <= atol + 1e-5 * Math.abs(p2[i][0]) &&
      Math.abs(p[1] - p2[i][1]) <= atol + 1e-5 * Math.abs(p2[i][1]));
  }

  // -- Updaters ------------------------------------------------------------

  addUpdater(fn, callNow = true) {
    this.updaters.push(fn);
    if (callNow) fn(this, 0);
    return this;
  }

  removeUpdater(fn) {
    this.updaters = this.updaters.filter((u) => u !== fn);
    return this;
  }

  clearUpdaters() {
    for (const m of this.getFamily()) m.updaters = [];
    return this;
  }

  update(dt = 0) {
    for (const m of this.getFamily()) for (const u of m.updaters) u(m, dt);
    return this;
  }

  // -- Alignment and interpolation (mobject.py) -----------------------------

  isAlignedWith(mobject) {
    if (this.points.length !== mobject.points.length) return false;
    if (this.submobjects.length !== mobject.submobjects.length) return false;
    return this.submobjects.every((s, i) => s.isAlignedWith(mobject.submobjects[i]));
  }

  alignDataAndFamily(mobject) {
    this.alignFamily(mobject);
    this.alignData(mobject);
    return this;
  }

  alignData(mobject) {
    const fam1 = this.getFamily();
    const fam2 = mobject.getFamily();
    fam1.forEach((m, i) => m.alignPoints(fam2[i]));
    return this;
  }

  alignPoints(mobject) {
    const n = Math.max(this.points.length, mobject.points.length);
    const resize = (pts) => {
      if (!pts.length || pts.length === n) return pts;
      return Array.from({ length: n }, (_, i) => [...pts[Math.floor((i * pts.length) / n)]]);
    };
    this.points = resize(this.points);
    mobject.points = resize(mobject.points);
    return this;
  }

  alignFamily(mobject) {
    const n1 = this.submobjects.length;
    const n2 = mobject.submobjects.length;
    if (n1 !== n2) {
      this.addNMoreSubmobjects(Math.max(0, n2 - n1));
      mobject.addNMoreSubmobjects(Math.max(0, n1 - n2));
    }
    this.submobjects.forEach((s, i) => s.alignFamily(mobject.submobjects[i]));
    return this;
  }

  addNMoreSubmobjects(n) {
    if (n === 0) return this;
    const curr = this.submobjects.length;
    if (curr === 0) {
      const nullMob = this.copy();
      nullMob.submobjects = [];
      nullMob.points = [[...this.getCenter()]];
      this.submobjects = Array.from({ length: n }, () => nullMob.copy());
      return this;
    }
    const target = curr + n;
    const repeatIndices = Array.from({ length: target }, (_, i) => Math.floor((i * curr) / target));
    const out = [];
    this.submobjects.forEach((s, i) => {
      out.push(s);
      const factor = repeatIndices.filter((r) => r === i).length;
      for (let k = 1; k < factor; k++) out.push(s.invisibleCopy());
    });
    this.submobjects = out;
    return this;
  }

  invisibleCopy() {
    return this.copy().setOpacity(0);
  }

  setOpacity(opacity, recurse = true) {
    if (recurse) {
      for (const sm of this.submobjects) sm.setOpacity(opacity, true);
    }
    return this;
  }

  fade(darkness = 0.5, recurse = true) {
    if (recurse) {
      for (const sm of this.submobjects) sm.fade(darkness, true);
    }
    return this;
  }

  /** This mobject becomes the blend of two aligned ones, alpha of the way. */
  interpolate(mobject1, mobject2, alpha, pathFunc = straightPath) {
    if (mobject1.points.length && mobject1.points.length === mobject2.points.length) {
      this.points = pathFunc(mobject1.points, mobject2.points, alpha);
    }
    return this;
  }

  pointwiseBecomePartial(mobject, a, b) {
    void mobject;
    void a;
    void b;
    return this;
  }
}

// ---------------------------------------------------------------------------

export class VMobject extends Mobject {
  constructor({
    color = null, strokeColor = null, strokeWidth = DEFAULT_STROKE_WIDTH,
    strokeOpacity = 1, fillColor = null, fillOpacity = 0, strokeBehind = false,
  } = {}) {
    super();
    this.strokeRgb = colorToRgb(strokeColor || color || COLORS.GREY_A);
    this.strokeOpacity = strokeOpacity;
    if (Array.isArray(strokeWidth)) {
      if (strokeWidth.length === 0) {
        this.strokeWidth = 0;
        this.strokeProfile = null;
      } else if (strokeWidth.length === 1) {
        this.strokeWidth = strokeWidth[0];
        this.strokeProfile = null;
      } else {
        this.strokeProfile = [...strokeWidth];
        this.strokeWidth = Math.max(...strokeWidth);
      }
    } else {
      this.strokeWidth = strokeWidth;
      this.strokeProfile = null;
    }
    this.fillRgb = colorToRgb(fillColor || color || COLORS.GREY_C);
    this.fillOpacity = fillOpacity;
    this.strokeBehind = strokeBehind;
  }

  copyStyleInto(clone) {
    clone.strokeRgb = [...this.strokeRgb];
    clone.fillRgb = [...this.fillRgb];
    clone.strokeOpacity = this.strokeOpacity;
    clone.fillOpacity = this.fillOpacity;
    clone.strokeWidth = this.strokeWidth;
    clone.strokeProfile = this.strokeProfile ? [...this.strokeProfile] : null;
    clone.strokeBehind = this.strokeBehind;
  }

  // -- Style -----------------------------------------------------------------

  setFill(color = null, opacity = null, recurse = true) {
    for (const m of recurse ? this.getFamily() : [this]) {
      if (!(m instanceof VMobject)) continue;
      if (color !== null) m.fillRgb = colorToRgb(color);
      if (opacity !== null) m.fillOpacity = opacity;
    }
    return this;
  }

  setStroke(color = null, width = null, opacity = null, recurse = true) {
    for (const m of recurse ? this.getFamily() : [this]) {
      if (!(m instanceof VMobject)) continue;
      if (color !== null) m.strokeRgb = colorToRgb(color);
      if (opacity !== null) m.strokeOpacity = opacity;
      if (Array.isArray(width)) {
        if (width.length === 0) {
          m.strokeWidth = 0;
          m.strokeProfile = null;
        } else if (width.length === 1) {
          m.strokeWidth = width[0];
          m.strokeProfile = null;
        } else {
          m.strokeProfile = [...width];
          m.strokeWidth = Math.max(...width);
        }
      } else if (width !== null) {
        m.strokeWidth = width;
        m.strokeProfile = null;
      }
    }
    return this;
  }

  setColor(color, opacity = null, recurse = true) {
    this.setFill(color, opacity, recurse);
    return this.setStroke(color, null, opacity, recurse);
  }

  setStrokeOpacity(opacity, recurse = true) {
    return this.setStroke(null, null, opacity, recurse);
  }

  setFillOpacity(opacity, recurse = true) {
    return this.setFill(null, opacity, recurse);
  }

  setOpacity(opacity, recurse = true) {
    this.setFill(null, opacity, recurse);
    this.setStroke(null, null, opacity, recurse);
    if (recurse) {
      for (const m of this.getFamily()) {
        if (!(m instanceof VMobject)) m.setOpacity(opacity, false);
      }
    }
    return this;
  }

  fade(darkness = 0.5, recurse = true) {
    for (const m of recurse ? this.getFamily() : [this]) {
      if (m instanceof VMobject) {
        m.fillOpacity *= 1 - darkness;
        m.strokeOpacity *= 1 - darkness;
      } else {
        m.fade(darkness, false);
      }
    }
    return this;
  }

  setBackstroke(color = COLORS.BLACK, width = 3) {
    for (const m of this.getFamily()) {
      if (!(m instanceof VMobject)) continue;
      m.strokeRgb = colorToRgb(color);
      m.strokeWidth = width;
      m.strokeOpacity = 1;
      m.strokeBehind = true;
    }
    return this;
  }

  getFillColor() { return rgbToHex(this.fillRgb); }
  getStrokeColor() { return rgbToHex(this.strokeRgb); }
  getFillOpacity() { return this.fillOpacity; }
  getStrokeOpacity() { return this.strokeOpacity; }
  getStrokeWidth() { return this.strokeWidth; }

  getColor() {
    return this.fillOpacity > 0 ? this.getFillColor() : this.getStrokeColor();
  }

  matchStyle(other) {
    for (const [m, o] of zipFamilies(this, other)) {
      if (m instanceof VMobject && o instanceof VMobject) o.copyStyleInto(m);
    }
    return this;
  }

  // -- Paths -------------------------------------------------------------------

  setPoints(points) {
    this.points = points.map((p) => [...p]);
    return this;
  }

  setPointsAsCorners(corners) {
    const points = [];
    corners.forEach((c, i) => {
      if (i > 0) points.push(lerpPoint(corners[i - 1], c, 0.5));
      points.push([...c]);
    });
    return this.setPoints(points);
  }

  startNewPath(point) {
    if (this.points.length) this.points.push([...this.points[this.points.length - 1]], [...point]);
    else this.points = [[...point]];
    return this;
  }

  addLineTo(point) {
    const last = this.points[this.points.length - 1];
    this.points.push(lerpPoint(last, point, 0.5), [...point]);
    return this;
  }

  addSubpath(points) {
    if (!this.points.length) return this.setPoints(points);
    const last = this.points[this.points.length - 1];
    if (!(Math.abs(points[0][0] - last[0]) < 1e-8 && Math.abs(points[0][1] - last[1]) < 1e-8)) {
      this.startNewPath(points[0]);
    }
    this.points.push(...points.slice(1).map((p) => [...p]));
    return this;
  }

  getSubpaths() {
    return getSubpaths(this.points);
  }

  getNumCurves() {
    return Math.floor(this.points.length / 2);
  }

  insertNCurves(n) {
    for (const m of this.getFamily()) {
      if (m.getNumCurves() > 0) m.points = insertNCurvesToPointList(n, m.points);
    }
    return this;
  }

  getArcLength() {
    let total = 0;
    for (const sp of getSubpaths(this.points)) {
      for (let i = 0; i + 2 < sp.length; i += 2) {
        const [a0, h, a1] = sp.slice(i, i + 3);
        let prev = a0;
        for (let k = 1; k <= 8; k++) {
          const t = k / 8;
          const p = [
            (1 - t) * (1 - t) * a0[0] + 2 * t * (1 - t) * h[0] + t * t * a1[0],
            (1 - t) * (1 - t) * a0[1] + 2 * t * (1 - t) * h[1] + t * t * a1[1],
          ];
          total += Math.hypot(p[0] - prev[0], p[1] - prev[1]);
          prev = p;
        }
      }
    }
    return total;
  }

  /** The point a proportion of the way along (by curve count, as manim's quick version). */
  pointFromProportion(alpha) {
    const n = this.getNumCurves();
    if (n === 0) return this.points[0] || this.getCenter();
    const scaled = Math.min(Math.max(alpha, 0), 1) * n;
    const i = Math.min(Math.floor(scaled), n - 1);
    const t = scaled - i;
    const [a0, h, a1] = this.points.slice(2 * i, 2 * i + 3);
    return [
      (1 - t) * (1 - t) * a0[0] + 2 * t * (1 - t) * h[0] + t * t * a1[0],
      (1 - t) * (1 - t) * a0[1] + 2 * t * (1 - t) * h[1] + t * t * a1[1],
    ];
  }

  alignPoints(mobject) {
    if (!(mobject instanceof VMobject)) return super.alignPoints(mobject);
    if (this.points.length === mobject.points.length) return this;
    const [p1, p2] = alignPointLists(this.points, mobject.points, this.getCenter(), mobject.getCenter());
    this.points = p1;
    mobject.points = p2;
    return this;
  }

  pointwiseBecomePartial(vmobject, a, b) {
    this.points = partialPoints(vmobject.points, a, b);
    return this;
  }

  interpolate(m1, m2, alpha, pathFunc = straightPath) {
    super.interpolate(m1, m2, alpha, pathFunc);
    if (m1 instanceof VMobject && m2 instanceof VMobject) {
      this.strokeRgb = m1.strokeRgb.map((v, i) => lerp(v, m2.strokeRgb[i], alpha));
      this.fillRgb = m1.fillRgb.map((v, i) => lerp(v, m2.fillRgb[i], alpha));
      this.strokeOpacity = lerp(m1.strokeOpacity, m2.strokeOpacity, alpha);
      this.fillOpacity = lerp(m1.fillOpacity, m2.fillOpacity, alpha);
      this.strokeWidth = lerp(m1.strokeWidth, m2.strokeWidth, alpha);
      if (m1.strokeProfile || m2.strokeProfile) {
        const n = Math.max(m1.strokeProfile?.length || 1, m2.strokeProfile?.length || 1);
        const profile = (m) => Array.from({ length: n }, (_, i) =>
          m.strokeProfile ? m.strokeProfile[Math.floor((i * m.strokeProfile.length) / n)] : m.strokeWidth);
        const w1 = profile(m1);
        const w2 = profile(m2);
        this.strokeProfile = w1.map((v, i) => lerp(v, w2[i], alpha));
      } else {
        this.strokeProfile = null;
      }
    }
    return this;
  }
}

export class VGroup extends VMobject {
  constructor(...mobjects) {
    super();
    const flat = mobjects.length === 1 && Array.isArray(mobjects[0]) ? mobjects[0] : mobjects;
    this.add(...flat);
  }

  /** Merges consecutive compatible leaf VMobjects while preserving paint order. */
  flatten(options = {}) {
    this.submobjects = flattenVMobjects(this, options).submobjects;
    this.points = [];
    return this;
  }
}

/**
 * Merges consecutive leaf VMobjects with identical paint style (and no
 * strokeProfile) into one multi-subpath VMobject per contiguous run, preserving
 * exact z-stacking order. Translucent shapes are kept separate by default so
 * overlapping alpha compositing stays faithful (pass { mergeTranslucent: true }
 * to opt in when shapes do not overlap).
 */
export function flattenVMobjects(mobjectOrList, { mergeTranslucent = false } = {}) {
  const roots = Array.isArray(mobjectOrList) ? mobjectOrList : [mobjectOrList];
  const leaves = roots.flatMap((m) => m.familyMembersWithPoints());
  const out = new VGroup();
  let lastKey = null;
  let lastMerged = null;
  for (const mob of leaves) {
    const translucent =
      (mob.fillOpacity > 0 && mob.fillOpacity < 1) ||
      (mob.strokeOpacity > 0 && mob.strokeOpacity < 1 && mob.strokeWidth > 0);
    if (!(mob instanceof VMobject) || mob.strokeProfile || (translucent && !mergeTranslucent)) {
      const clone = mob.copy();
      clone.submobjects = [];
      out.add(clone);
      lastKey = null;
      lastMerged = null;
      continue;
    }
    const key = [
      rgbToHex(mob.fillRgb), mob.fillOpacity.toFixed(4),
      rgbToHex(mob.strokeRgb), mob.strokeOpacity.toFixed(4),
      Number(mob.strokeWidth).toFixed(4), mob.strokeBehind ? 1 : 0,
      mob.fixedInFrame ? 1 : 0,
    ].join("|");
    if (key === lastKey && lastMerged) {
      lastMerged.addSubpath(mob.points);
    } else {
      const merged = new VMobject();
      mob.copyStyleInto(merged);
      merged.fixedInFrame = !!mob.fixedInFrame;
      merged.addSubpath(mob.points);
      out.add(merged);
      lastKey = key;
      lastMerged = merged;
    }
  }
  return out;
}

export class Group extends Mobject {
  constructor(...mobjects) {
    super();
    const flat = mobjects.length === 1 && Array.isArray(mobjects[0]) ? mobjects[0] : mobjects;
    this.add(...flat);
  }
}

/** A point that can be animated: a mobject with one point and no paint. */
export class VectorizedPoint extends VMobject {
  constructor(location = ORIGIN) {
    super({ strokeWidth: 0, fillOpacity: 0 });
    this.points = [[...location]];
  }
}

export function zipFamilies(...mobjects) {
  const families = mobjects.map((m) => m.getFamily());
  const n = Math.min(...families.map((f) => f.length));
  return Array.from({ length: n }, (_, i) => families.map((f) => f[i]));
}
