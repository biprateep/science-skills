// motion/deck.js: binds scenes to reveal.js slides.
//
//   <section data-scene="euler"></section>
//
//   import { startDeck } from "./motion/deck.js";
//   startDeck({ theme: "dark", scenes: { euler } });
//
// Each scene's next() calls become reveal.js fragments, so the presenter's
// clicker, the keyboard, the overview and the URL hash (#/3/2) all step
// through animations exactly as they step through fragments. Stepping
// forward plays the new step in real time; any other move (back, jump,
// reload, overview) rebuilds the step's end state at once. "R" replays
// the current step.

import { StepScene, countSteps, runScene } from "./player.js";
import { SvgRenderer } from "./render.js";
import { preloadTex } from "./tex.js";
import { getTheme, setTheme } from "./theme.js";

const SVG_NS = "http://www.w3.org/2000/svg";

function stageOf(section) {
  let svg = section.querySelector("svg.motion-stage");
  if (!svg) {
    svg = document.createElementNS(SVG_NS, "svg");
    svg.classList.add("motion-stage");
    section.prepend(svg);
  }
  return svg;
}

function addStepFragments(section, steps) {
  section.querySelectorAll(".motion-step").forEach((el) => el.remove());
  for (let k = 1; k < steps; k++) {
    const marker = document.createElement("span");
    marker.className = "fragment motion-step";
    marker.setAttribute("aria-hidden", "true");
    section.appendChild(marker);
  }
}

const visibleSteps = (section) => section.querySelectorAll(".motion-step.visible").length;

function numberSlides(Reveal) {
  Reveal.getSlides().forEach((section, i) => {
    if (section.hasAttribute("data-no-number") || section.querySelector(".slide-number-house")) return;
    const n = document.createElement("div");
    n.className = "slide-number-house";
    n.textContent = String(i + 1);
    section.appendChild(n);
  });
}

/**
 * Starts the deck.
 * @param {object} options
 * @param {"dark"|"light"} options.theme 3b1b's look or the house look
 * @param {Object<string, Function>} options.scenes construct functions by name
 * @param {string[]} options.tex formulas to typeset before the first slide
 * @param {boolean} options.numbers number slides (default: light theme only)
 * @param {object} options.reveal extra reveal.js options
 * @param {object} options.Reveal the reveal.js module (default: window.Reveal)
 */
export async function startDeck({ theme = "dark", scenes = {}, tex = [], numbers = null, reveal = {}, Reveal = globalThis.Reveal } = {}) {
  setTheme(theme);
  document.documentElement.dataset.theme = getTheme().name;
  if (tex.length) await preloadTex(tex);

  const sections = [...document.querySelectorAll(".reveal .slides section[data-scene]")];
  const state = new Map();
  for (const section of sections) {
    const construct = scenes[section.dataset.scene];
    if (!construct) throw new Error(`no scene named "${section.dataset.scene}"`);
    const steps = await countSteps(construct);
    addStepFragments(section, steps);
    state.set(section, { construct, steps, renderer: new SvgRenderer(stageOf(section)), token: null });
  }

  const show = (section, target, animate) => {
    const s = state.get(section);
    if (!s) return null;
    if (s.token) s.token.cancelled = true;
    s.token = {};
    s.run = runScene(s.construct, { target, animate, renderer: s.renderer, token: s.token });
    s.run.then((scene) => { if (!scene.token.cancelled) s.scene = scene; });
    return s.run;
  };
  const stop = (section) => {
    const s = state.get(section);
    if (s?.token) s.token.cancelled = true;
  };

  await Reveal.initialize({
    width: 1920,
    height: 1080,
    margin: 0,
    center: false,
    controls: false,
    progress: false,
    transition: "none",
    backgroundTransition: "none",
    hash: true,
    pdfSeparateFragments: false,
    keyboard: { 82: () => { const c = Reveal.getCurrentSlide(); show(c, visibleSteps(c), true); } },
    ...reveal,
  });
  if (numbers ?? getTheme().name === "light") numberSlides(Reveal);

  // For scripts (render_deck.py): settle the current slide at the end of
  // its visible step and describe what is on it.
  globalThis.motionDeck = {
    Reveal,
    theme: getTheme().name,
    steps: () => Reveal.getSlides().map((section) => state.get(section)?.steps ?? 1),
    /** Plays the current slide's visible step again, in real time. */
    replay() {
      const section = Reveal.getCurrentSlide();
      return state.has(section) ? show(section, visibleSteps(section), true) : Promise.resolve(null);
    },
    async settle() {
      const section = Reveal.getCurrentSlide();
      if (!state.has(section)) return null;
      const scene = await show(section, visibleSteps(section), false);
      return describe(section, scene);
    },
  };

  const printing = Reveal.isPrintView?.() ?? /print-pdf/.test(location.search);
  if (printing) {
    for (const section of sections) await show(section, Infinity, false);
    return Reveal;
  }

  Reveal.on("slidechanged", (event) => {
    if (event.previousSlide) stop(event.previousSlide);
    const section = event.currentSlide;
    const k = visibleSteps(section);
    const forward = !event.previousSlide || event.indexh > Reveal.getIndices(event.previousSlide).h;
    show(section, k, forward && k === 0);
  });
  Reveal.on("fragmentshown", (event) => {
    const section = Reveal.getCurrentSlide();
    if (event.fragments.some((f) => f.classList.contains("motion-step"))) show(section, visibleSteps(section), true);
  });
  Reveal.on("fragmenthidden", (event) => {
    const section = Reveal.getCurrentSlide();
    if (event.fragments.some((f) => f.classList.contains("motion-step"))) show(section, visibleSteps(section), false);
  });
  Reveal.on("overviewshown", () => {
    for (const section of sections) show(section, Infinity, false);
  });

  const current = Reveal.getCurrentSlide();
  for (const section of sections) {
    if (section !== current) show(section, visibleSteps(section), false);
  }
  if (current) show(current, visibleSteps(current), visibleSteps(current) === 0);
  return Reveal;
}

/** Bounding boxes of what a scene shows, in scene units, for checks. */
function describe(section, scene) {
  const [fx, fy, fw, fh] = scene.frame.getRegion();
  const boxes = scene.mobjects.filter((m) => m.familyMembersWithPoints().length).map((m) => {
    const [dl, , ur] = m.getBoundingBox();
    return { kind: m.constructor.name, latex: m.latex ?? null, box: [dl[0], dl[1], ur[0], ur[1]] };
  });
  return { scene: section.dataset.scene, step: scene.step, time: scene.time, frame: [fx, fy, fx + fw, fy + fh], boxes, hasTitle: !!section.querySelector(".slide-title") };
}

export { StepScene };
