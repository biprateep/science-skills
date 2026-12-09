// Scenes for a light (house-style) deck. One async function per
// <section data-scene="name">; each `await s.next()` is a click.
// Units: the frame is 14.2 x 8, origin at the slide centre, y up; 1 unit
// is 135 px. The HTML title and dash occupy y > 2.5, so the content area
// is y from 2.5 down to -3.35 and x from -6.75 to 6.75.
import {
  Axes, COLORS, DecimalNumber, Dot, FlashAround, Indicate, ShowCreation,
  Tex, TransformMatchingTex, ValueTracker, Write, alwaysRedraw, linear,
} from "./motion/index.js";

const CONTENT_CENTER = [0, -0.4];

export async function equation(s) {
  const eq = (await Tex.create(String.raw`\class{lhs}{\nabla \cdot \mathbf{E}} = \frac{\rho}{\varepsilon_0}`, { fontSize: 72 })).moveTo(CONTENT_CENTER);
  await s.play(new Write(eq));
  await s.next();
  await s.play(new Indicate(eq.get("lhs")));
  await s.next();
  const solved = (await Tex.create(String.raw`\rho = \varepsilon_0 \, \nabla \cdot \mathbf{E}`, { fontSize: 72 })).moveTo(CONTENT_CENTER);
  await s.play(new TransformMatchingTex(eq, solved));
  await s.wait(0.5);
  await s.play(new FlashAround(solved.get("\\rho")));
}

export async function graph(s) {
  const axes = new Axes({ xRange: [-1, 6, 1], yRange: [-1.5, 1.5, 0.5], width: 10, height: 4.5 }).moveTo(CONTENT_CENTER);
  const curve = axes.getGraph((x) => Math.sin(x) * Math.exp(-0.2 * x), { color: COLORS.BLUE });
  await s.play(new ShowCreation(axes, { lagRatio: 0.01 }));
  await s.play(new ShowCreation(curve), { runTime: 2 });
  await s.next();
  const x = new ValueTracker(0);
  const dot = alwaysRedraw(() => new Dot({ point: axes.inputToGraphPoint(x.getValue(), curve), fillColor: COLORS.YELLOW }));
  const readout = new DecimalNumber(0, { numDecimalPlaces: 2 }).moveTo([5.5, 2]);
  readout.addUpdater((m) => m.setValue(curve.underlyingFunction(x.getValue())));
  s.add(dot, readout);
  await s.play(x.animate.setValue(5), { runTime: 4, rateFunc: linear });
}
