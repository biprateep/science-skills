// The cases of gen_frames.py, built with our library and written as SVG.
//
// Usage: node frames.mjs OUT_DIR

import fs from "node:fs";
import path from "node:path";

import * as A from "../../assets/motion/animation.js";
import { COLORS, DOWN, LEFT, PI, RIGHT, UP, add, mul } from "../../assets/motion/core.js";
import { VGroup } from "../../assets/motion/mobject.js";
import { renderSvg } from "../../assets/motion/render.js";
import { Scene } from "../../assets/motion/scene.js";
import * as S from "../../assets/motion/shapes.js";
import { Tex, preloadTex, setTexConverter } from "../../assets/motion/tex.js";
import { nodeConverter } from "../js/mathjax-node.mjs";

const EULER = String.raw`e^{i\pi} + 1 = \frac{a}{b}`;
const INTEGRAL = String.raw`\int_0^1 x^2\,dx`;

const { BLUE, GREEN, RED, TEAL, WHITE } = COLORS;

const STATIC = {
  tex_static(scene) {
    scene.add(
      new Tex(EULER, { t2c: { "\\pi": COLORS.YELLOW } }).shift(UP),
      new Tex(INTEGRAL, { fontSize: 96 }).shift(mul(DOWN, 2)),
    );
  },
  static_shapes(scene) {
    scene.add(
      new S.Circle(),
      new S.Square().shift(mul(RIGHT, 2.5)).setFill(BLUE, 0.5),
      new S.Arrow(mul(LEFT, 3), add(LEFT, UP)),
      new S.Dot({ point: add(mul(LEFT, 3), mul(DOWN, 2)) }),
      new S.Line(mul(DOWN, 3), add(mul(DOWN, 3), mul(RIGHT, 4))),
      new S.RegularPolygon({ n: 6 }).shift(add(mul(LEFT, 4.5), mul(UP, 2))),
      new S.Triangle().setFill(GREEN, 1).shift(add(mul(RIGHT, 4.5), mul(UP, 2))),
    );
  },
  highlights(scene) {
    const square = new S.Square({ sideLength: 1.5 }).setFill(TEAL, 1);
    scene.add(
      square,
      new S.SurroundingRectangle(square),
      new S.Underline(square),
      new S.Square().shift(mul(RIGHT, 3)).setFill(RED, 1).setBackstroke(WHITE, 12),
    );
  },
  camera_zoom(scene) {
    scene.add(new S.Circle(), new S.Square({ sideLength: 1 }).shift(RIGHT));
    scene.frame.scale(0.5).shift(mul(RIGHT, 0.5));
  },
};

const squares = () => new VGroup(...Array.from({ length: 6 }, () => new S.Square({ sideLength: 0.8 }).setFill(WHITE, 1))).arrange(RIGHT);

const ANIMATIONS = {
  transform_half: [() => new A.Transform(new S.Circle(), new S.Square()), 0.5],
  create_partial: [() => new A.ShowCreation(new S.Circle({ radius: 2 })), 0.4],
  fadein_shift: [() => new A.FadeIn(new S.Square().setFill(BLUE, 1), { shift: UP }), 0.5],
  indicate_peak: [() => new A.Indicate(new S.Square().setFill(BLUE, 1)), 0.5],
  write_early: [() => new A.Write(squares()), 0.3],
  write_late: [() => new A.Write(squares()), 0.7],
  lagged_fadein: [
    () => new A.LaggedStartMap((m, o) => new A.FadeIn(m, o), new VGroup(...Array.from({ length: 5 }, () => new S.Circle({ radius: 0.5 }))).arrange(RIGHT), { shift: UP }),
    0.4,
  ],
  flash_around: [() => new A.FlashAround(new S.Square()), 0.5],
  tex_write: [() => new A.Write(new Tex(EULER, { fontSize: 96 })), 0.5],
  arc_transform: [
    () => new A.Transform(new S.Square().shift(mul(LEFT, 3)), new S.Circle().shift(mul(RIGHT, 3)), { pathArc: PI / 2 }),
    0.5,
  ],
};

export function buildCase(name) {
  const scene = new Scene();
  if (STATIC[name]) {
    STATIC[name](scene);
  } else {
    const [make, alpha] = ANIMATIONS[name];
    const anim = make();
    scene.beginAnimations([anim]);
    anim.interpolate(alpha);
    scene.updateMobjects(0);
  }
  return scene;
}

export const CASES = [...Object.keys(STATIC), ...Object.keys(ANIMATIONS)];

if (process.argv[1] && import.meta.url.endsWith(path.basename(process.argv[1]))) {
  setTexConverter(nodeConverter());
  await preloadTex([EULER, INTEGRAL]);
  const out = process.argv[2];
  fs.mkdirSync(out, { recursive: true });
  for (const name of CASES) {
    fs.writeFileSync(path.join(out, `${name}.svg`), renderSvg(buildCase(name)));
    console.log(name);
  }
}
