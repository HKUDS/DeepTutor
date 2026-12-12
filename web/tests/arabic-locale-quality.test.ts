import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.join(process.cwd(), "locales");
const catalog = (locale: string, name = "app") => JSON.parse(
  fs.readFileSync(path.join(root, locale, `${name}.json`), "utf8"),
) as Record<string, string>;
const english = catalog("en");
const arabic = catalog("ar");
// Only reviewed brands, identifiers, URLs and language endonyms are invariant.
// Ordinary English labels must be translated, even if they are Title Case.
const invariantValues = new Set([
  "*.md",
  "<h2>...</h2>",
  "Alibaba DashScope (Qwen)",
  "Anthropic (Claude)",
  "Baidu Qianfan",
  "Bilibili",
  "Chart.js",
  "Claude Code",
  "Codex",
  "DeepSeek",
  "DeepTutor",
  "Deutsch",
  "Dito",
  "Docker",
  "Docling",
  "English",
  "Français",
  "GeoGebra",
  "GitHub",
  "Glob",
  "Google Gemini",
  "Grok CLI",
  "HTML",
  "Invidious",
  "Italiano",
  "Japanese",
  "KB",
  "Kimi CLI",
  "Kiwix / ZIM",
  "L1",
  "L2",
  "L3",
  "LiteParse",
  "LlamaIndex",
  "MCP",
  "Magyar",
  "MarginNote 4",
  "Markdown",
  "Mermaid",
  "MiMo Code",
  "MinerU PDF",
  "MiniMax",
  "Moonshot (Kimi)",
  "OAuth",
  "Obsidian",
  "OpenAI",
  "OpenAI Chat Completions",
  "OpenAI Responses",
  "OpenClaw",
  "OpenRouter",
  "PaddleOCR AI Studio",
  "Polish",
  "Portuguese",
  "PyMuPDF4LLM",
  "Python",
  "RAG",
  "Redis",
  "SiliconFlow",
  "Tika",
  "Tiếng Việt",
  "Türkçe",
  "Ukrainian",
  "VolcEngine (Doubao)",
  "Volcengine Speech (Doubao)",
  "Whisper",
  "YouTube",
  "Zhipu AI (GLM)",
  "concept_map",
  "docs/",
  "esc",
  "geogebra",
  "gpt-4o",
  "http://127.0.0.1:3000",
  "http://localhost:8080",
  "http://localhost:9621",
  "https://",
  "https://docs.deeptutor.info/",
  "https://example.com",
  "https://youtu.be/…",
  "legacy_diagram",
  "markitdown",
  "mermaid",
  "my-archive",
  "opencode",
  "wikipedia_en_all",
  "youtube-transcript-api"
]);
const tokens = (text: string) => (text.match(/\{\{[^}]+\}\}|<\/?[A-Za-z][^>]*>|\{[A-Za-z_][A-Za-z0-9_]*\}|%[sd]/g) ?? []).sort();
const pluralSuffix = /_(zero|one|two|few|many|other)$/;

test("Arabic covers every current English key without obsolete non-plural copy", () => {
  assert.deepEqual(Object.keys(english).filter(key => !Object.hasOwn(arabic, key)), []);
  assert.deepEqual(Object.keys(arabic).filter(key => !Object.hasOwn(english, key) &&
    !(pluralSuffix.test(key) && Object.hasOwn(english, key.replace(pluralSuffix, "_other")))), []);
});

test("Arabic preserves every interpolation and markup token and has no English prose fallback", () => {
  for (const [key, target] of Object.entries(arabic)) {
    const source = english[key] ?? english[key.replace(pluralSuffix, "_other")];
    assert.equal(typeof target, "string", key);
    assert.ok(target.trim(), key);
    assert.ok(!target.includes("__UNTRANSLATED__"), key);
    assert.deepEqual(tokens(target), tokens(source), `placeholder/markup: ${key}`);
    const letters = source.replace(/\{\{[^}]+\}\}/g, "");
    if (invariantValues.has(source) || !/[A-Za-z]/.test(letters)) continue;
    assert.notEqual(target, source, `unchanged English: ${key}`);
    assert.match(target, /[\u0600-\u06ff]/, `missing Arabic: ${key}`);
  }
});

test("Arabic includes all six CLDR categories for every pluralized message", () => {
  const categories = new Intl.PluralRules("ar").resolvedOptions().pluralCategories;
  assert.deepEqual([...categories].sort(), ["few", "many", "one", "other", "two", "zero"]);
  const bases = new Set(Object.keys(english).filter(key => /_(one|other)$/.test(key))
    .map(key => key.replace(pluralSuffix, "")));
  for (const base of bases) for (const category of categories) {
    assert.ok(arabic[`${base}_${category}`], `${base}_${category}`);
  }
});

test("Arabic common copy matches its app bundle and every language names Arabic", () => {
  const common = catalog("ar", "common");
  assert.deepEqual(Object.keys(common).sort(), Object.keys(catalog("en", "common")).sort());
  for (const [key, value] of Object.entries(common)) {
    assert.equal(value, arabic[key], key);
  }
  for (const locale of fs.readdirSync(root)) {
    if (fs.existsSync(path.join(root, locale, "app.json")))
      assert.equal(catalog(locale)["language.arabic"], "العربية", locale);
  }
});
