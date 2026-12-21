// motion/tex.js: LaTeX as glyph mobjects, from MathJax's SVG output.
//
// manim compiles TeX to SVG and turns each glyph into a VMobject; here
// MathJax 4 (fontCache "none", New Computer Modern) does the compiling and
// this module flattens its SVG: every glyph <path> and rule <rect> becomes
// a VMobject in manim units, with the transforms above it applied. Sizes
// follow manim's Tex: display style, font_size 48 by default, a "0" exactly
// font_size / 144 units tall, the whole formula centred at the origin,
// white fill, no stroke.
//
// Parts are selected the way manim's t2c / isolate / select_part do, but by
// MathJax's own markup: every node carries the TeX it came from
// (data-latex), and \class{name}{...} tags a node with a name. So
//   tex.get("x^2")          the glyphs of each x^2 in the formula
//   tex.get("lhs")          the glyphs under \class{lhs}{...}
// and Tex(..., { t2c: { x: BLUE } }) colours every x.
//
// MathJax is loaded by the page (vendor/mathjax/tex-svg.js) or, under Node,
// handed in with setTexConverter(). Conversion is asynchronous while fonts
// load, so build formulas with `await Tex.create(...)`, or preload them
// with `await preloadTex([...])` and then use `new Tex(...)`.

import { COLORS } from "./core.js";
import { VGroup, VMobject, flattenVMobjects } from "./mobject.js";
import { svgPathToPoints } from "./svgpath.js";

const cache = new Map();
let converter = null;
let unitsPerZero = null; // MathJax height of a "0", for calibration.

/**
 * Sets how LaTeX becomes SVG markup: {sync(latex), async(latex)}, each
 * returning the markup of MathJax's <svg> for a display-style formula.
 */
export function setTexConverter(c) {
  converter = c;
  cache.clear();
  unitsPerZero = null;
}

/** The converter for a page that has loaded MathJax 4's tex-svg component. */
export function browserConverter(MathJax = globalThis.MathJax) {
  const markup = (node) => {
    const svg = node.querySelector ? node.querySelector("svg") : node;
    return svg.outerHTML;
  };
  return {
    sync: (latex) => markup(MathJax.tex2svg(latex, { display: true })),
    async: async (latex) => markup(await MathJax.tex2svgPromise(latex, { display: true })),
  };
}

function getConverter() {
  if (!converter && globalThis.MathJax?.tex2svg) converter = browserConverter();
  if (!converter) throw new Error("No TeX converter: load MathJax or call setTexConverter()");
  return converter;
}

function markupSync(latex) {
  if (!cache.has(latex)) cache.set(latex, getConverter().sync(latex));
  return cache.get(latex);
}

async function markupAsync(latex) {
  if (!cache.has(latex)) cache.set(latex, await getConverter().async(latex));
  return cache.get(latex);
}

/** Converts formulas ahead of time, so `new Tex(...)` needs no waiting. */
export async function preloadTex(latexList) {
  await markupAsync("0");
  for (const latex of latexList) await markupAsync(latex);
}

// ---------------------------------------------------------------------------
// A small XML reader: MathJax's SVG is elements and attributes only.
// ---------------------------------------------------------------------------

const TAG = /<(\/?)([A-Za-z][\w:-]*)((?:\s+[\w:-]+\s*=\s*"[^"]*")*)\s*(\/?)>/g;
const ATTR = /([\w:-]+)\s*=\s*"([^"]*)"/g;

export function parseSvg(markup) {
  const root = { tag: "#root", attrs: {}, children: [] };
  const stack = [root];
  for (const [, closing, tag, attrText, selfClosing] of markup.matchAll(TAG)) {
    if (closing) {
      while (stack.length > 1 && stack.pop().tag !== tag);
      continue;
    }
    const attrs = {};
    for (const [, k, v] of attrText.matchAll(ATTR)) attrs[k] = v.replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"');
    const node = { tag, attrs, children: [], parent: stack[stack.length - 1] };
    stack[stack.length - 1].children.push(node);
    if (!selfClosing) stack.push(node);
  }
  return root;
}

// Affine matrices [a, b, c, d, e, f]: x' = a x + c y + e, y' = b x + d y + f.
const IDENTITY = [1, 0, 0, 1, 0, 0];

function multiply(m, n) {
  return [
    m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
    m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
  ];
}

export function parseTransform(text = "") {
  let m = IDENTITY;
  for (const [, op, args] of text.matchAll(/(\w+)\s*\(([^)]*)\)/g)) {
    const v = args.split(/[\s,]+/).filter(Boolean).map(Number);
    let t = IDENTITY;
    if (op === "translate") t = [1, 0, 0, 1, v[0], v[1] ?? 0];
    else if (op === "scale") t = [v[0], 0, 0, v[1] ?? v[0], 0, 0];
    else if (op === "matrix") t = v;
    else if (op === "rotate") {
      const a = (v[0] * Math.PI) / 180;
      t = [Math.cos(a), Math.sin(a), -Math.sin(a), Math.cos(a), 0, 0];
    }
    m = multiply(m, t);
  }
  return m;
}

const apply = (m, [x, y]) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];

const isFraction = (node) => node?.attrs["data-mml-node"] === "mfrac";

/** Children in TeX's drawing order: a fraction is numerator, bar, denominator. */
function drawOrder(node) {
  if (!isFraction(node)) return node.children;
  const bar = node.children.filter((c) => c.tag === "rect");
  const parts = node.children.filter((c) => c.tag !== "rect");
  return parts.length === 2 ? [parts[0], ...bar, parts[1]] : node.children;
}

/** Every glyph and rule as {points, symbol, node}, in MathJax units, y up. */
export function flattenGlyphs(root) {
  const glyphs = [];
  const walk = (node, matrix) => {
    let m = matrix;
    if (node.tag === "svg" && node.parent && node.parent.tag !== "#root") {
      m = multiply(m, [1, 0, 0, 1, Number(node.attrs.x || 0), Number(node.attrs.y || 0)]);
    }
    if (node.attrs.transform) m = multiply(m, parseTransform(node.attrs.transform));
    if (node.tag === "path" && node.attrs.d) {
      const points = svgPathToPoints(node.attrs.d).map((p) => apply(m, p));
      const code = node.attrs["data-c"];
      glyphs.push({ points, symbol: code ? String.fromCodePoint(parseInt(code, 16)) : "", node });
    } else if (node.tag === "rect") {
      // MathJax runs a fraction bar 0.1em past its parts on each side
      // (common/Wrappers/mfrac.js, "2 * pad + 0.2"); TeX's bar is the
      // width of the wider part, so trim it back.
      const trim = isFraction(node.parent) && Number(node.attrs.width) > 200 ? 100 : 0;
      const x = Number(node.attrs.x || 0) + trim;
      const y = Number(node.attrs.y || 0);
      const w = Number(node.attrs.width || 0) - 2 * trim;
      const h = Number(node.attrs.height || 0);
      const corners = [[x + w, y], [x, y], [x, y + h], [x + w, y + h], [x + w, y]].map((p) => apply(m, p));
      const points = [];
      corners.forEach((c, i) => {
        if (i > 0) points.push([(c[0] + corners[i - 1][0]) / 2, (c[1] + corners[i - 1][1]) / 2]);
        points.push(c);
      });
      glyphs.push({ points, symbol: "—", node });
    }
    for (const child of drawOrder(node)) walk(child, m);
  };
  walk(root, IDENTITY);
  // MathJax's root group flips y (scale(1,-1)) for screen coordinates;
  // flip again so y points up, as in manim.
  for (const g of glyphs) g.points = g.points.map(([x, y]) => [x, -y]);
  return glyphs;
}

function zeroHeight() {
  if (unitsPerZero === null) {
    const [zero] = flattenGlyphs(parseSvg(markupSync("0")));
    const ys = zero.points.map((p) => p[1]);
    unitsPerZero = Math.max(...ys) - Math.min(...ys);
  }
  return unitsPerZero;
}

// ---------------------------------------------------------------------------
// Mobjects.
// ---------------------------------------------------------------------------

export class Tex extends VGroup {
  constructor(latex, { fontSize = 48, color = COLORS.WHITE, t2c = {}, flatten = false, ...style } = {}) {
    super();
    this.latex = latex;
    this.fontSize = fontSize;
    const root = parseSvg(markupSync(latex));
    const scale = fontSize / 144 / zeroHeight();
    for (const g of flattenGlyphs(root)) {
      const glyph = new VMobject({ fillColor: color, fillOpacity: 1, strokeWidth: 0, strokeColor: color, ...style });
      glyph.points = g.points.map(([x, y]) => [x * scale, y * scale]);
      glyph.symbol = g.symbol;
      glyph.texNode = g.node;
      this.add(glyph);
    }
    this.center();
    for (const [key, c] of Object.entries(t2c)) this.get(key).setColor(c);
    if (flatten) this.submobjects = flattenVMobjects(this).submobjects;
  }

  /** Builds a Tex, waiting for MathJax to load any font data it needs. */
  static async create(input, options = {}) {
    await markupAsync("0");
    await markupAsync(this.toLatex(input));
    return new this(input, options);
  }

  static toLatex(input) {
    return input;
  }

  glyphs() {
    return this.submobjects;
  }

  /** One VGroup per node whose TeX is `key` or that \class tags `key`. */
  getAll(key) {
    const groups = new Map();
    for (const glyph of this.submobjects) {
      for (let n = glyph.texNode; n; n = n.parent) {
        const classes = (n.attrs.class || "").split(/\s+/);
        if (n.attrs["data-latex"] === key || classes.includes(key)) {
          if (!groups.has(n)) groups.set(n, new VGroup());
          groups.get(n).add(glyph);
          break;
        }
      }
    }
    return new VGroup(...groups.values());
  }

  /** The glyphs of every match of `key`, as one VGroup. */
  get(key) {
    return new VGroup(...this.getAll(key).submobjects.flatMap((g) => g.submobjects));
  }
}

/** Text set by TeX in the formula's font (manim's TexText). */
export class TexText extends Tex {
  constructor(text, options = {}) {
    super(TexText.toLatex(text), options);
  }

  static toLatex(text) {
    return `\\text{${text}}`;
  }
}

/** A number drawn with Tex digits; setValue redraws it (manim's DecimalNumber). */
export class DecimalNumber extends VGroup {
  constructor(value = 0, { numDecimalPlaces = 2, includeSign = false, unit = "", fontSize = 48, color = COLORS.WHITE } = {}) {
    super();
    Object.assign(this, { numDecimalPlaces, includeSign, unit, fontSize, color });
    this.setValue(value);
  }

  format(value) {
    let s = value.toFixed(this.numDecimalPlaces);
    if (/^-0\.?0*$/.test(s)) s = s.slice(1);
    if (this.includeSign && value >= 0) s = `+${s}`;
    return s + this.unit;
  }

  setValue(value) {
    const center = this.submobjects.length ? this.getCenter() : null;
    const style = this.submobjects[0];
    this.value = value;
    const tex = new Tex(this.format(value), { fontSize: this.fontSize, color: this.color });
    if (style) tex.setFill(style.getFillColor(), style.getFillOpacity());
    this.submobjects = tex.submobjects;
    if (center) this.moveTo(center);
    return this;
  }

  getValue() {
    return this.value;
  }
}
