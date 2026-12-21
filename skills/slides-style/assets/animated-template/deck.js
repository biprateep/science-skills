// The deck's entry point: pick the theme, list the scenes, start.
import { startDeck } from "./motion/index.js";
import * as scenes from "./scenes.js";

await globalThis.MathJax.startup.promise;
await startDeck({
  theme: "{{THEME}}",
  scenes,
  controls: {{CONTROLS}},
  progress: {{PROGRESS}},
  menu: {{MENU}},
});
