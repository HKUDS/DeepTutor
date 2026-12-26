// Local authoring tool only. Never execute contributors' HTML in CI.
import { readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const { chromium } = require("playwright");
const sharp = require("sharp");
const dir = process.argv[2];
if (!dir) throw new Error("Usage: node scripts/prepare_interactive.mjs <lesson-directory>");
const html = await readFile(join(dir, "index.html"), "utf8");
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || "chrome",
  chromiumSandbox: true,
});
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, serviceWorkers: "block" });
  const failures = [];
  page.on("pageerror", error => failures.push(error.message));
  page.on("console", msg => { if (msg.type() === "error") failures.push(msg.text()); });
  await page.route("**/*", route => {
    failures.push("External request to " + route.request().url());
    return route.abort();
  });
  await page.setContent('<body style="margin:0"><iframe sandbox="allow-scripts" referrerpolicy="no-referrer" style="width:100%;height:100%;border:none;display:block"></iframe></body>');
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'";
  const doc = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + policy + '">' +
    html.replace(/^\s*<!doctype html>/i, "");
  await page.locator("iframe").evaluate((frame, url) => new Promise(resolve => {
    frame.onload = () => resolve(true);
    frame.src = url;
  }), "data:text/html;base64," + Buffer.from(doc).toString("base64"));
  await page.frameLocator("iframe").locator("body").waitFor({ timeout: 5000 });
  const image = await page.screenshot({ animations: "disabled" });
  if (failures.length) throw new Error(failures.join("\n"));
  const preview = await sharp(image).webp({ quality: 88 }).toBuffer();
  await writeFile(join(dir, "preview.webp"), preview, { flag: "wx" });
} finally {
  await browser.close();
}
