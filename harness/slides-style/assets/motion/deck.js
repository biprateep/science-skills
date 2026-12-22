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

import { StepScene, countSteps, fixedClock, runScene } from "./player.js";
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

function installSlideMenu(Reveal) {
  if (document.querySelector(".motion-menu-btn")) return;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "motion-menu-btn";
  btn.title = "Slide index (M)";
  btn.setAttribute("aria-label", "Slide index");
  btn.setAttribute("aria-expanded", "false");
  btn.textContent = "☰";

  const drawer = document.createElement("nav");
  drawer.className = "motion-menu-drawer";
  drawer.setAttribute("aria-label", "Slides");

  const slides = Reveal.getSlides();
  const items = slides.map((section, idx) => {
    const titleEl = section.querySelector(".slide-title, h1, h2");
    const label = titleEl?.textContent?.trim() || section.dataset.scene || section.id || `Slide ${idx + 1}`;
    const item = document.createElement("button");
    item.type = "button";
    item.textContent = `${idx + 1}. ${label}`;
    item.addEventListener("click", () => {
      const { h, v } = Reveal.getIndices(section);
      Reveal.slide(h, v);
      toggle(false);
    });
    drawer.appendChild(item);
    return { item, section };
  });

  const syncActive = () => {
    const current = Reveal.getCurrentSlide();
    items.forEach(({ item, section }) => item.classList.toggle("active", section === current));
  };
  const toggle = (force) => {
    const open = force ?? !drawer.classList.contains("open");
    drawer.classList.toggle("open", open);
    btn.setAttribute("aria-expanded", String(open));
    if (open) syncActive();
  };
  btn.addEventListener("click", () => toggle());
  Reveal.on("slidechanged", syncActive);
  document.addEventListener("keydown", (ev) => {
    if (ev.target && /INPUT|TEXTAREA|SELECT/.test(ev.target.tagName)) return;
    if (ev.key === "Escape" && drawer.classList.contains("open")) toggle(false);
    else if ((ev.key === "m" || ev.key === "M") && !ev.ctrlKey && !ev.metaKey && !ev.altKey) toggle();
  });
  document.body.append(btn, drawer);
  syncActive();
}

function showMissingSceneBanner(section, name) {
  const banner = document.createElement("div");
  banner.className = "motion-error-banner";
  banner.textContent = `Scene "${name}" was not found in scenes.js. Hard-reload (Ctrl+Shift+R) if a cached module is stale.`;
  section.appendChild(banner);
}

/**
 * Starts the deck.
 * @param {object} options
 * @param {"dark"|"light"} options.theme 3b1b's look or the house look
 * @param {Object<string, Function>} options.scenes construct functions by name
 * @param {string[]} options.tex formulas to typeset before the first slide
 * @param {boolean} options.numbers number slides (default: light theme only)
 * @param {boolean} options.controls show subtle Reveal navigation arrows
 * @param {boolean} options.progress show subtle Reveal progress bar
 * @param {boolean} options.menu show a collapsible slide-index menu drawer
 * @param {object} options.reveal extra reveal.js options
 * @param {object} options.Reveal the reveal.js module (default: window.Reveal)
 */
export async function startDeck({
  theme = "dark", scenes = {}, tex = [], numbers = null,
  controls = false, progress = false, menu = false,
  reveal = {}, Reveal = globalThis.Reveal,
} = {}) {
  setTheme(theme);
  document.documentElement.dataset.theme = getTheme().name;
  if (tex.length) await preloadTex(tex);

  const sections = [...document.querySelectorAll(".reveal .slides section[data-scene]")];
  const state = new Map();
  for (const section of sections) {
    const name = section.dataset.scene;
    const construct = scenes[name];
    if (!construct) {
      console.error(`no scene named "${name}"`);
      showMissingSceneBanner(section, name);
      continue;
    }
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
    controls,
    controlsLayout: controls ? "edges" : "bottom-right",
    progress,
    transition: "none",
    backgroundTransition: "none",
    hash: true,
    pdfSeparateFragments: false,
    keyboard: { 82: () => { const c = Reveal.getCurrentSlide(); show(c, visibleSteps(c), true); } },
    ...reveal,
  });
  if (numbers ?? getTheme().name === "light") numberSlides(Reveal);
  if (menu) installSlideMenu(Reveal);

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
      if (section && typeof section.getAnimations === "function") {
        for (const anim of section.getAnimations({ subtree: true })) {
          try { anim.finish(); } catch {}
        }
      }
      if (!state.has(section)) return null;
      const scene = await show(section, visibleSteps(section), false);
      return describe(section, scene);
    },
    /**
     * Deterministically samples intermediate frames during the current step
     * by elapsed step time, retaining only the requested fraction snapshots.
     */
    async sampleMid(fractions = [0.25, 0.5, 0.75]) {
      const section = Reveal.getCurrentSlide();
      const s = state.get(section);
      if (!s) return [];
      const target = visibleSteps(section);
      const startTime = target > 0
        ? (await runScene(s.construct, { target: target - 1, animate: false })).time
        : 0;
      const endTime = (await runScene(s.construct, { target, animate: false })).time;
      const duration = endTime - startTime;
      if (duration <= 0.05) return [];
      const wanted = fractions
        .map((fraction) => ({ fraction, at: startTime + fraction * duration }))
        .sort((a, b) => a.at - b.at);
      const clock = fixedClock(20);
      const picked = [];
      let nextIdx = 0;
      const recorder = {
        render(scene) {
          const current = scene.logicalTime;
          while (nextIdx < wanted.length && current >= wanted[nextIdx].at - 1e-6) {
            picked.push({ fraction: wanted[nextIdx].fraction, state: describe(section, scene) });
            nextIdx += 1;
          }
        },
      };
      await runScene(s.construct, { target, animate: true, clock, renderer: recorder });
      return picked;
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
