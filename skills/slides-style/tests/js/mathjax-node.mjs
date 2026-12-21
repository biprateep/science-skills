// A TeX converter for Node, so tests run MathJax as decks do in the browser:
// MathJax 4.1.3, SVG output, fontCache "none", New Computer Modern.

import { liteAdaptor } from "@mathjax/src/mjs/adaptors/liteAdaptor.js";
import { RegisterHTMLHandler } from "@mathjax/src/mjs/handlers/html.js";
import "@mathjax/src/mjs/input/tex/ams/AmsConfiguration.js";
import "@mathjax/src/mjs/input/tex/base/BaseConfiguration.js";
import "@mathjax/src/mjs/input/tex/html/HtmlConfiguration.js";
import { TeX } from "@mathjax/src/mjs/input/tex.js";
import { mathjax } from "@mathjax/src/mjs/mathjax.js";
import { SVG } from "@mathjax/src/mjs/output/svg.js";
import "@mathjax/src/mjs/util/asyncLoad/esm.js";
import { MathJaxNewcmFont } from "@mathjax/mathjax-newcm-font/mjs/svg.js";

export function nodeConverter() {
  const adaptor = liteAdaptor();
  RegisterHTMLHandler(adaptor);
  const doc = mathjax.document("", {
    InputJax: new TeX({ packages: ["base", "ams", "html"] }),
    OutputJax: new SVG({ fontCache: "none", fontData: MathJaxNewcmFont }),
  });
  const markup = (node) => adaptor.outerHTML(adaptor.firstChild(node));
  return {
    sync: (latex) => markup(doc.convert(latex, { display: true })),
    async: async (latex) => markup(await mathjax.handleRetriesFor(() => doc.convert(latex, { display: true }))),
  };
}
