// Scenes for a dark (3Blue1Brown) deck. One async function per
// <section data-scene="name">; each `await s.next()` is a click.
// Units: the frame is 14.2 x 8, origin at the centre, y up.
import {
  Axes, COLORS, DOWN, DecimalNumber, Dot, FadeIn, FadeOut, FlashAround,
  Indicate, LaggedStart, ShowCreation, Tex, TexText, TransformMatchingTex,
  ValueTracker, VGroup, Write, alwaysRedraw, linear,
} from "./motion/index.js";

const { BLUE, YELLOW, GREY_B } = COLORS;

export async function cover(s) {
  const title = (await TexText.create("Gauss's Law \\& Its Uses", { fontSize: 72 })).shift([0, 0.6]);
  const name = (await TexText.create("Ada Example", { fontSize: 40 })).nextTo(title, DOWN, { buff: 0.8 });
  const place = (await TexText.create("Example University", { fontSize: 32, color: GREY_B })).nextTo(name, DOWN);
  await s.play(new Write(title));
  await s.play(new FadeIn(new VGroup(name, place), { shift: [0, 0.25] }));
}

export async function equation(s) {
  const eq = await Tex.create(String.raw`\class{lhs}{\nabla \cdot \mathbf{E}} = \frac{\rho}{\varepsilon_0}`, { fontSize: 72 });
  await s.play(new Write(eq));
  await s.next();
  s.play(new Indicate(eq.get("lhs")));
  await s.next();
  const solved = new Tex(String.raw`\rho = \varepsilon_0 \, \nabla \cdot \mathbf{E}`, { fontSize: 72 });
  await s.play(new TransformMatchingTex(eq, solved));
  await s.wait(0.5);
  await s.play(new FlashAround(solved.get("\\rho")));
}

export async function graph(s) {
  const axes = new Axes({ xRange: [-1, 6, 1], yRange: [-1.5, 1.5, 0.5], width: 10, height: 4.5 });
  const curve = axes.getGraph((x) => Math.sin(x) * Math.exp(-0.2 * x), { color: BLUE });
  await s.play(new ShowCreation(axes, { lagRatio: 0.01 }));
  await s.play(new ShowCreation(curve), { runTime: 2 });
  await new Promise((resolve) => setTimeout(resolve, 1500));
  await s.next();
  const x = new ValueTracker(0);
  const dot = alwaysRedraw(() => new Dot({ point: axes.inputToGraphPoint(x.getValue(), curve), fillColor: YELLOW }));
  const readout = new DecimalNumber(0, { numDecimalPlaces: 2 }).toCorner([1, 1]);
  readout.addUpdater((m) => m.setValue(curve.underlyingFunction(x.getValue())));
  s.add(dot, readout);
  await s.play(x.animate.setValue(5), { runTime: 4, rateFunc: linear });
}

export async function closing(s) {
  const thanks = await TexText.create("Thank you", { fontSize: 96 });
  await s.play(new LaggedStart(...thanks.glyphs().map((g) => new FadeIn(g, { shift: [0, 0.3] })), { lagRatio: 0.1 }));
  await s.next();
  await s.play(new FadeOut(thanks));
}
