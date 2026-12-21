// motion/render.js: draws a Scene as SVG, the way manim's camera does.
//
// Conventions taken from manimlib's renderer and shaders:
//   * the visible frame is FRAME_WIDTH x FRAME_HEIGHT units, y up;
//   * a stroke width of w is 0.01 * w units of a default-scale frame, so
//     strokes keep their on-screen width when the camera zooms
//     (shaders/stroke.wgsl, STROKE_WIDTH_CONVERSION);
//   * fills use the non-zero winding rule (renderer/drawing.py stencils
//     with "not-equal" zero);
//   * each mobject draws its fill, then its stroke, unless its stroke is
//     set behind (a backstroke);
//   * mobjects draw in scene order, each family depth first.
//
// renderSvg() returns markup (used in Node for tests and snapshots);
// SvgRenderer keeps one <path> per mobject in a live <svg> and updates it
// in place each frame.

import { FRAME_HEIGHT, FRAME_WIDTH, rgbToHex, subpathEndIndices } from "./core.js";
import { VMobject } from "./mobject.js";
import { ImageMobject } from "./shapes.js";
import { getTheme } from "./theme.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const STROKE_WIDTH_CONVERSION = 0.01;
const fmt = (x) => {
  const s = x.toFixed(4);
  return s === "-0.0000" ? "0" : s.replace(/\.?0+$/, "");
};

/** SVG path data for manim's quadratic point list. */
export function pathData(points) {
  if (points.length < 3) return "";
  const parts = [];
  let start = 0;
  for (const end of subpathEndIndices(points)) {
    const sp = points.slice(start, end + 1);
    start = end + 2;
    if (sp.length < 3) continue;
    let d = `M${fmt(sp[0][0])} ${fmt(sp[0][1])}`;
    for (let i = 1; i + 1 < sp.length; i += 2) {
      d += `Q${fmt(sp[i][0])} ${fmt(sp[i][1])} ${fmt(sp[i + 1][0])} ${fmt(sp[i + 1][1])}`;
    }
    const first = sp[0];
    const last = sp[sp.length - 1];
    if (Math.hypot(first[0] - last[0], first[1] - last[1]) < 1e-6) d += "Z";
    parts.push(d);
  }
  return parts.join("");
}

/** Width at point index i of n, reading a profile of any length linearly. */
function profileAt(profile, i, n) {
  if (profile.length === 1) return profile[0];
  if (profile.length === n || n <= 1) return profile[Math.min(i, profile.length - 1)];
  const x = (i / (n - 1)) * (profile.length - 1);
  const k = Math.min(Math.floor(x), profile.length - 2);
  return profile[k] + (profile[k + 1] - profile[k]) * (x - k);
}

/**
 * Exact coordinate-snapshot cache so unchanged static mobjects skip path
 * formatting every frame while any point mutation invalidates immediately.
 */
const pathCache = new WeakMap();

function cachedPathData(mob) {
  const pts = mob.points;
  const len = pts.length;
  if (len < 3) return "";
  const prev = pathCache.get(mob);
  if (prev && prev.coords.length === len * 2) {
    let same = true;
    const coords = prev.coords;
    for (let i = 0; i < len; i++) {
      if (coords[2 * i] !== pts[i][0] || coords[2 * i + 1] !== pts[i][1]) {
        same = false;
        break;
      }
    }
    if (same) return prev.d;
  }
  const coords = new Float64Array(len * 2);
  for (let i = 0; i < len; i++) {
    coords[2 * i] = pts[i][0];
    coords[2 * i + 1] = pts[i][1];
  }
  const d = pathData(pts);
  pathCache.set(mob, { coords, d });
  return d;
}

function escapeXmlAttr(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function imageItem(mob) {
  if (!(mob instanceof ImageMobject) || mob.opacity <= 0 || mob.points.length < 4) return null;
  // Corners are [bottom-left, bottom-right, top-right, top-left] in y-up scene coords.
  const [p0, , p2, p3] = mob.points;
  const ux = p2[0] - p3[0];
  const uy = p2[1] - p3[1];
  const vx = p0[0] - p3[0];
  const vy = p0[1] - p3[1];
  const width = Math.hypot(ux, uy);
  const height = Math.hypot(vx, vy);
  if (width <= 1e-6 || height <= 1e-6) return null;
  return {
    kind: "image",
    href: mob.src,
    width,
    height,
    matrix: [ux / width, uy / width, vx / height, vy / height, p3[0], p3[1]],
    opacity: mob.opacity,
    preserveAspectRatio: mob.preserveAspectRatio,
    clipCircle: !!mob.clipCircle,
  };
}

function imageAttributes(item) {
  const a = {
    href: item.href,
    x: "0",
    y: "0",
    width: fmt(item.width),
    height: fmt(item.height),
    opacity: fmt(item.opacity),
    preserveAspectRatio: item.preserveAspectRatio,
    transform: `matrix(${item.matrix.map(fmt).join(",")})`,
  };
  if (item.clipCircle) a["clip-path"] = "circle(50% at 50% 50%)";
  return a;
}

/**
 * The drawing instructions for one mobject: a list of path items, each
 * {d, fill, fillOpacity, stroke, strokeOpacity, strokeWidth, behind},
 * or an image item ({kind: "image", ...}) for ImageMobject.
 * A variable-width stroke (a stroke profile) becomes one item per curve.
 */
export function drawItems(mob, frameScale = 1) {
  if (mob instanceof ImageMobject) {
    const item = imageItem(mob);
    return item ? [item] : [];
  }
  if (!(mob instanceof VMobject) || mob.points.length < 3) return [];
  const toUnits = STROKE_WIDTH_CONVERSION * (mob.fixedInFrame ? 1 : frameScale);
  const fillOn = mob.fillOpacity > 0;
  const strokeOn = mob.strokeOpacity > 0 && mob.strokeWidth > 0;
  if (!fillOn && !strokeOn) return [];
  const style = {
    fill: rgbToHex(mob.fillRgb),
    fillOpacity: mob.fillOpacity,
    stroke: rgbToHex(mob.strokeRgb),
    strokeOpacity: mob.strokeOpacity,
    behind: mob.strokeBehind,
  };
  const d = cachedPathData(mob);
  if (!mob.strokeProfile) {
    return [{ ...style, d, fillOpacity: fillOn ? mob.fillOpacity : 0, strokeWidth: strokeOn ? mob.strokeWidth * toUnits : 0 }];
  }
  const items = [];
  if (fillOn) items.push({ ...style, d, strokeWidth: 0 });
  if (strokeOn) {
    const pts = mob.points;
    const n = pts.length;
    for (let i = 0; i + 2 < n; i += 2) {
      const [a0, h, a1] = [pts[i], pts[i + 1], pts[i + 2]];
      if (a0[0] === h[0] && a0[1] === h[1] && i > 0) continue;
      const w = (
        profileAt(mob.strokeProfile, i, n) +
        2 * profileAt(mob.strokeProfile, i + 1, n) +
        profileAt(mob.strokeProfile, i + 2, n)
      ) / 4;
      if (w <= 1e-3) continue;
      items.push({
        ...style,
        d: `M${fmt(a0[0])} ${fmt(a0[1])}Q${fmt(h[0])} ${fmt(h[1])} ${fmt(a1[0])} ${fmt(a1[1])}`,
        fillOpacity: 0,
        strokeWidth: w * toUnits,
        round: true,
      });
    }
  }
  return items;
}

function cameraOf(scene) {
  const [x, y, w, h] = scene.frame.getRegion();
  return { cx: x + w / 2, cy: y + h / 2, scale: h / FRAME_HEIGHT };
}

const VIEWBOX = `${fmt(-FRAME_WIDTH / 2)} ${fmt(-FRAME_HEIGHT / 2)} ${fmt(FRAME_WIDTH)} ${fmt(FRAME_HEIGHT)}`;

function cameraTransform({ cx, cy, scale }) {
  return `scale(${fmt(1 / scale)},${fmt(-1 / scale)}) translate(${fmt(-cx)},${fmt(-cy)})`;
}

function itemAttributes(item) {
  const a = {
    d: item.d,
    fill: item.fillOpacity > 0 ? item.fill : "none",
    "fill-opacity": fmt(item.fillOpacity),
    "fill-rule": "nonzero",
    stroke: item.strokeWidth > 0 ? item.stroke : "none",
    "stroke-opacity": fmt(item.strokeOpacity),
    "stroke-width": fmt(item.strokeWidth),
    "stroke-linejoin": item.round ? "round" : "miter",
    "stroke-miterlimit": "2",
    "stroke-linecap": item.round ? "round" : "butt",
  };
  if (item.behind) a["paint-order"] = "stroke fill";
  return a;
}

/** Markup for the scene's current frame: a complete <svg> element. */
export function renderSvg(scene, { background = getTheme().background, width = 1920, height = 1080 } = {}) {
  const camera = cameraOf(scene);
  const layers = { scene: [], fixed: [] };
  for (const mob of scene.getMobjectFamilyMembers()) {
    for (const item of drawItems(mob, camera.scale)) {
      if (item.kind === "image") {
        const attrs = Object.entries(imageAttributes(item))
          .map(([k, v]) => `${k}="${escapeXmlAttr(v)}"`)
          .join(" ");
        (mob.fixedInFrame ? layers.fixed : layers.scene).push(`<image ${attrs}/>`);
      } else {
        const attrs = Object.entries(itemAttributes(item)).map(([k, v]) => `${k}="${v}"`).join(" ");
        (mob.fixedInFrame ? layers.fixed : layers.scene).push(`<path ${attrs}/>`);
      }
    }
  }
  return [
    `<svg xmlns="${SVG_NS}" viewBox="${VIEWBOX}" width="${width}" height="${height}">`,
    `<rect x="${fmt(-FRAME_WIDTH / 2)}" y="${fmt(-FRAME_HEIGHT / 2)}" width="${fmt(FRAME_WIDTH)}" height="${fmt(FRAME_HEIGHT)}" fill="${background}"/>`,
    `<g transform="${cameraTransform(camera)}">${layers.scene.join("")}</g>`,
    `<g transform="scale(1,-1)">${layers.fixed.join("")}</g>`,
    "</svg>",
  ].join("");
}

/** Live renderer: one <svg>, its paths reused frame to frame. */
export class SvgRenderer {
  constructor(svg, { background = null } = {}) {
    this.svg = svg;
    svg.setAttribute("viewBox", VIEWBOX);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    if (background) {
      const bg = document.createElementNS(SVG_NS, "rect");
      for (const [k, v] of Object.entries({ x: -FRAME_WIDTH / 2, y: -FRAME_HEIGHT / 2, width: FRAME_WIDTH, height: FRAME_HEIGHT, fill: background })) {
        bg.setAttribute(k, v);
      }
      svg.appendChild(bg);
    }
    this.sceneLayer = document.createElementNS(SVG_NS, "g");
    this.fixedLayer = document.createElementNS(SVG_NS, "g");
    this.fixedLayer.setAttribute("transform", "scale(1,-1)");
    svg.append(this.sceneLayer, this.fixedLayer);
    this.pool = [];
    this.imagePool = [];
  }

  render(scene) {
    const camera = cameraOf(scene);
    this.sceneLayer.setAttribute("transform", cameraTransform(camera));
    const items = [];
    for (const mob of scene.getMobjectFamilyMembers()) {
      for (const item of drawItems(mob, camera.scale)) items.push([mob.fixedInFrame ? this.fixedLayer : this.sceneLayer, item]);
    }
    const order = new Map([[this.sceneLayer, []], [this.fixedLayer, []]]);
    let pathIdx = 0;
    let imgIdx = 0;
    for (const [layer, item] of items) {
      if (item.kind === "image") {
        if (imgIdx >= this.imagePool.length) this.imagePool.push(document.createElementNS(SVG_NS, "image"));
        const el = this.imagePool[imgIdx++];
        const attrs = imageAttributes(item);
        if (!attrs["clip-path"]) el.removeAttribute("clip-path");
        for (const [k, v] of Object.entries(attrs)) {
          if (el.getAttribute(k) !== String(v)) el.setAttribute(k, v);
        }
        order.get(layer).push(el);
      } else {
        if (pathIdx >= this.pool.length) this.pool.push(document.createElementNS(SVG_NS, "path"));
        const el = this.pool[pathIdx++];
        const attrs = itemAttributes(item);
        if (!attrs["paint-order"]) el.removeAttribute("paint-order");
        for (const [k, v] of Object.entries(attrs)) {
          if (el.getAttribute(k) !== String(v)) el.setAttribute(k, v);
        }
        order.get(layer).push(el);
      }
    }
    for (let i = pathIdx; i < this.pool.length; i++) this.pool[i].remove();
    for (let i = imgIdx; i < this.imagePool.length; i++) this.imagePool[i].remove();
    for (const [layer, els] of order) {
      els.forEach((el, k) => {
        if (layer.children[k] !== el) layer.insertBefore(el, layer.children[k] || null);
      });
    }
  }
}
