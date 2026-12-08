#!/usr/bin/env node
/**
 * Render one or more TeX math expressions to standalone MathJax SVG strings.
 *
 * Input (stdin JSON):  { "formulas": ["\\begin{bmatrix}1&2\\\\3&4\\end{bmatrix}"] }
 * Output (stdout JSON): { "svgs": [{ "svg": "<svg ...>...</svg>", "viewBox": [x, y, w, h] }] }
 *
 * Uses mathjax-full with fontCache="local" so every SVG embeds its own glyph
 * <path> definitions — no headless browser or external web fonts required.
 */

import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const { mathjax } = require("mathjax-full/js/mathjax.js");
const { TeX } = require("mathjax-full/js/input/tex.js");
const { SVG } = require("mathjax-full/js/output/svg.js");
const { liteAdaptor } = require("mathjax-full/js/adaptors/liteAdaptor.js");
const { RegisterHTMLHandler } = require("mathjax-full/js/handlers/html.js");
const { AllPackages } = require("mathjax-full/js/input/tex/AllPackages.js");

const raw = readFileSync(0, "utf8");
const payload = JSON.parse(raw || "{}");
const formulas = Array.isArray(payload.formulas) ? payload.formulas : [];

const adaptor = liteAdaptor();
RegisterHTMLHandler(adaptor);

const tex = new TeX({
  packages: AllPackages,
});
const svgOutput = new SVG({
  fontCache: "local",
});
const doc = mathjax.document("", { InputJax: tex, OutputJax: svgOutput });

const svgs = formulas.map((expr) => {
  const node = doc.convert(String(expr || ""), { display: true });
  const svgHtml = adaptor.innerHTML(node);
  const vbMatch = svgHtml.match(/viewBox="([^"]+)"/);
  const viewBox = vbMatch
    ? vbMatch[1].trim().split(/\s+/).map((n) => Number.parseFloat(n))
    : [0, 0, 1000, 500];
  return {
    svg: svgHtml,
    viewBox,
  };
});

process.stdout.write(JSON.stringify({ svgs }));
