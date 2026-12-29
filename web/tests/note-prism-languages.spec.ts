import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import chatLanguages from "react-syntax-highlighter/dist/esm/languages/prism/supported-languages";

import { hasNotePrismGrammar, NOTE_PRISM_LANGUAGES } from "@/features/notes/components/notePrismLanguages";
import { resolveNotePrismLanguage } from "@/features/notes/components/notePrismHighlight";

/**
 * The notes grammar/alias tables are generated from `refractor/lang/*.js`
 * (`node ./scripts/sync-note-prism-tables.mjs`). These tests are the drift guard
 * for the part that matters at runtime: a language the chat renderer can colour
 * must also be colourable in notes, and every alias refractor registers must
 * resolve to the grammar it belongs to.
 */

const langDir = path.resolve(process.cwd(), "node_modules/refractor/lang");

function refractorTables(): { languages: string[]; aliases: Record<string, string> } {
  const languages: string[] = [];
  const aliases: Record<string, string> = {};
  for (const file of fs.readdirSync(langDir)) {
    if (!file.endsWith(".js")) continue;
    const id = file.slice(0, -3);
    languages.push(id);
    const source = fs.readFileSync(path.join(langDir, file), "utf8");
    const list = /\.aliases\s*=\s*\[([\s\S]*?)\]/.exec(source)?.[1] ?? "";
    for (const alias of list.matchAll(/["']([^"']+)["']/g)) {
      aliases[alias[1]] = id;
    }
  }
  return { languages, aliases };
}

describe("notes Prism language tables", () => {
  const refractor = refractorTables();

  it("covers every language the chat renderer can highlight", () => {
    const missing = (chatLanguages as readonly string[]).filter(
      (language) => !hasNotePrismGrammar(language),
    );
    expect(missing).toEqual([]);
  });

  it("stays in sync with the installed refractor grammars", () => {
    expect([...NOTE_PRISM_LANGUAGES]).toEqual(refractor.languages.sort());
  });

  it("maps every refractor alias onto its grammar", () => {
    const grammarIds = new Set(refractor.languages);
    const mismatched = Object.entries(refractor.aliases)
      // An alias that is itself a grammar id is refractor's own ambiguity; the
      // resolver checks the registry first, so those are handled at runtime.
      .filter(([alias]) => !grammarIds.has(alias))
      .filter(([alias, id]) => resolveNotePrismLanguage(alias) !== id);
    expect(mismatched).toEqual([]);
  });

  it("resolves plain languages to null and ids to themselves", () => {
    for (const plain of ["", "text", "txt", "plain", "plaintext", "none", "  "]) {
      expect(resolveNotePrismLanguage(plain)).toBeNull();
    }
    for (const language of ["cpp", "python", "typescript", "json", "zig"]) {
      expect(resolveNotePrismLanguage(language)).toBe(language);
    }
    expect(resolveNotePrismLanguage("Java")).toBe("java");
    expect(resolveNotePrismLanguage("c++")).toBe("cpp");
    expect(resolveNotePrismLanguage("zsh")).toBe("bash");
    expect(resolveNotePrismLanguage("mjs")).toBe("javascript");
    expect(resolveNotePrismLanguage("cjs")).toBe("javascript");
  });
});
