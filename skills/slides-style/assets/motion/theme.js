// motion/theme.js: the two looks a deck can take.
//
// Scenes are written once, in manim's colour names (WHITE text, YELLOW
// highlights, BLUE/RED/GREEN shapes), and the theme decides what those
// names mean:
//
//   dark   3Blue1Brown's look: black ground and manim's palette as it is.
//   light  the house look of the slides-style skill: white ground, black
//          ink, red #C00000 as the one emphasis colour (manim's YELLOW
//          highlight), matplotlib's C0-C3 for drawn shapes.
//
// setTheme() rewrites the shared COLORS table before any scene is built,
// so defaults (white Tex, yellow Indicate, red Circle) and every colour
// interpolation run between the theme's own inks: nothing is re-coloured
// at draw time, and no in-between colour can fall outside the theme.

import { COLORS } from "./core.js";

const MANIM = { ...COLORS };

// Light theme: shades invert (a pale grey on black is a dark grey on
// white); hues take matplotlib's tab10 at full, darker tones for _D/_E and
// lighter for _A/_B, so contrast on white holds at every shade.
const TAB10 = {
  BLUE: "#1F77B4", TEAL: "#17BECF", GREEN: "#2CA02C", RED: "#D62728",
  MAROON: "#8C564B", PURPLE: "#9467BD", GOLD: "#BCBD22",
};

function mix(hex, other, t) {
  const a = hex.match(/\w\w/g).map((h) => parseInt(h, 16));
  const b = other.match(/\w\w/g).map((h) => parseInt(h, 16));
  return `#${a.map((v, i) => Math.round(v + (b[i] - v) * t).toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}

function lightPalette() {
  const p = { ...MANIM };
  for (const [hue, base] of Object.entries(TAB10)) {
    p[`${hue}_A`] = mix(base, "#FFFFFF", 0.5);
    p[`${hue}_B`] = mix(base, "#FFFFFF", 0.25);
    p[`${hue}_C`] = base;
    p[`${hue}_D`] = mix(base, "#000000", 0.2);
    p[`${hue}_E`] = mix(base, "#000000", 0.4);
  }
  // YELLOW is manim's highlight colour: the house emphasis red.
  Object.assign(p, {
    YELLOW_A: "#E08080", YELLOW_B: "#D04040", YELLOW_C: "#C00000", YELLOW_D: "#A00000", YELLOW_E: "#800000",
    GREY_A: "#222222", GREY_B: "#444444", GREY_C: "#777777", GREY_D: "#BBBBBB", GREY_E: "#DDDDDD",
    WHITE: "#000000", BLACK: "#FFFFFF", ORANGE: "#FF7F0E", PINK: "#E377C2", LIGHT_PINK: "#F0A8DC",
    GREY_BROWN: "#7F7F7F",
  });
  return p;
}

export const THEMES = {
  dark: { name: "dark", background: "#000000", palette: () => ({ ...MANIM }) },
  light: { name: "light", background: "#FFFFFF", palette: lightPalette },
};

let current = THEMES.dark;

/** Switches the palette; build scenes after calling this. */
export function setTheme(name = "dark") {
  const theme = THEMES[name];
  if (!theme) throw new Error(`unknown theme ${name}: use ${Object.keys(THEMES).join(" or ")}`);
  const palette = theme.palette();
  for (const hue of ["BLUE", "TEAL", "GREEN", "YELLOW", "GOLD", "RED", "MAROON", "PURPLE", "GREY"]) {
    palette[hue] = palette[`${hue}_C`];
  }
  Object.assign(COLORS, palette);
  current = theme;
  return theme;
}

export function getTheme() {
  return current;
}
