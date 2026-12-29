#!/usr/bin/env node
/**
 * Regenerates the Prism tables the notes code blocks rely on:
 *
 *   - `features/notes/components/notePrismLanguages.ts` — one lazy
 *     `import("refractor/<language>")` per grammar.
 *   - `features/notes/components/notePrismHighlight.ts` — the `alias -> id`
 *     table (refractor registers aliases inside the grammar modules, so they
 *     are unknown until that grammar has been imported).
 *
 * Both are read from the installed `refractor/lang/*.js`, i.e. the same
 * refractor build the chat renderer uses through `react-syntax-highlighter`.
 * Run after upgrading `refractor` (or whenever chat gains a language):
 *
 *   node ./scripts/sync-note-prism-tables.mjs          # rewrite the tables
 *   node ./scripts/sync-note-prism-tables.mjs --check  # fail if out of date
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, "..");
const langDir = path.join(webRoot, "node_modules/refractor/lang");
const languagesFile = path.join(webRoot, "features/notes/components/notePrismLanguages.ts");
const highlightFile = path.join(webRoot, "features/notes/components/notePrismHighlight.ts");

const GRAMMARS_START = "  // <generated:prism-grammars>";
const GRAMMARS_END = "  // </generated:prism-grammars>";
const ALIASES_START = "    // <generated:prism-aliases>";
const ALIASES_END = "    // </generated:prism-aliases>";

function readAliases(source) {
  const match = /\.aliases\s*=\s*\[([\s\S]*?)\]/.exec(source);
  if (!match) return [];
  return [...match[1].matchAll(/["']([^"']+)["']/g)].map((entry) => entry[1]);
}

/** Grammar ids and alias table exactly as refractor ships them. */
export function readTables() {
  const files = fs
    .readdirSync(langDir)
    .filter((name) => name.endsWith(".js") && name !== "index.js")
    .map((name) => name.slice(0, -3))
    .sort();

  const languages = [];
  const aliases = {};
  for (const id of files) {
    languages.push(id);
    for (const alias of readAliases(fs.readFileSync(path.join(langDir, `${id}.js`), "utf8"))) {
      aliases[alias] = id;
    }
  }
  return { languages, aliases };
}

function wrapEntries(entries, width) {
  const lines = [];
  let current = "";
  for (const entry of entries) {
    const next = current ? `${current},${entry}` : entry;
    if (current && next.length > width) {
      // The comma stays on the wrapped line: the fragments are concatenated, so
      // dropping it here would silently merge two aliases.
      lines.push(`${current},`);
      current = entry;
    } else {
      current = next;
    }
  }
  if (current) lines.push(current);
  return lines;
}

export function renderGrammarBlock({ languages }) {
  return [
    GRAMMARS_START,
    ...languages.map((id) => `  "${id}": () => import("refractor/${id}"),`),
    GRAMMARS_END,
  ].join("\n");
}

export function renderAliasBlock({ aliases }) {
  const entries = Object.keys(aliases)
    .sort()
    .map((alias) => `${alias}:${aliases[alias]}`);
  const lines = wrapEntries(entries, 68).map(
    (line, index, all) => `    ${JSON.stringify(line)}${index === all.length - 1 ? "" : " +"}`,
  );
  return [ALIASES_START, ...lines, ALIASES_END].join("\n");
}

function replaceBlock(source, start, end, block) {
  const from = source.indexOf(start);
  const to = source.indexOf(end);
  if (from < 0 || to < 0) {
    throw new Error(`generated markers not found (${start.trim()})`);
  }
  return source.slice(0, from) + block + source.slice(to + end.length);
}

function normalizeEol(source) {
  return source.replaceAll("\r\n", "\n");
}

function main() {
  const check = process.argv.includes("--check");
  const tables = readTables();
  const next = new Map([
    [
      languagesFile,
      replaceBlock(
        normalizeEol(fs.readFileSync(languagesFile, "utf8")),
        GRAMMARS_START,
        GRAMMARS_END,
        renderGrammarBlock(tables),
      ),
    ],
    [
      highlightFile,
      replaceBlock(
        normalizeEol(fs.readFileSync(highlightFile, "utf8")),
        ALIASES_START,
        ALIASES_END,
        renderAliasBlock(tables),
      ),
    ],
  ]);

  const stale = [...next].filter(
    ([file, source]) => normalizeEol(fs.readFileSync(file, "utf8")) !== source,
  );

  if (check) {
    if (stale.length > 0) {
      console.error("Prism tables are out of date; run `node ./scripts/sync-note-prism-tables.mjs`:");
      for (const [file] of stale) console.error(`  ${path.relative(webRoot, file)}`);
      process.exit(1);
    }
    return;
  }

  for (const [file, source] of stale) {
    fs.writeFileSync(file, source);
    console.log(`updated ${path.relative(webRoot, file)}`);
  }
  console.log(
    `prism tables: ${tables.languages.length} grammars, ${Object.keys(tables.aliases).length} aliases`,
  );
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
