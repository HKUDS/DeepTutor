/**
 * Parity contract: a code block in the notes editor must paint exactly the
 * colours the chat renderer paints for the same code, language and appearance
 * theme.
 *
 * The chat side is rendered by the real chat component chain
 * (react-syntax-highlighter -> refractor -> theme stylesheet), the notes side by
 * the BlockNote decorations. Both are then walked character by character and
 * compared, so this test does not reuse any of the notes-side colour logic.
 */

import { beforeAll, describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { PrismLight } from "@/components/common/rich-code-languages";
import { BlockNoteEditor, BlockNoteSchema, defaultBlockSpecs } from "@blocknote/core";
import { refractor } from "refractor/core";
import cpp from "refractor/cpp";
import javascript from "refractor/javascript";
import json from "refractor/json";
import python from "refractor/python";

import { getCodeBlockTheme } from "@/components/common/code-block-themes";
import { notePrismHighlight, setNotePrismStylesheet } from "@/features/notes/components/notePrismHighlight";
import { themeForeground, type PrismStylesheet } from "@/features/notes/components/notePrismTokens";

const schema = BlockNoteSchema.create({ blockSpecs: defaultBlockSpecs });

beforeAll(() => {
  refractor.register(cpp);
  refractor.register(javascript);
  refractor.register(json);
  refractor.register(python);
});

const SAMPLES: Record<string, string> = {
  cpp: `#include <cstdio>\n\nint main(int argc, char** argv) {\n  // greet\n  const char* name = argc > 1 ? argv[1] : "world";\n  std::printf("hello %s\\n", name);\n  return 0;\n}\n`,
  javascript: `export function total(items) {\n  /* sum */\n  return items.reduce((sum, item) => sum + item.price, 0);\n}\n\nconst label = \`total: \${total([{ price: 1.5 }])}\`;\n`,
  python: `import sys\n\nclass Greeter:\n    def __init__(self, name: str = "world") -> None:\n        self.name = name\n\n    def greet(self) -> str:\n        return f"hello {self.name}"\n\n\nif __name__ == "__main__":\n    print(Greeter(sys.argv[1] if len(sys.argv) > 1 else "world").greet())\n`,
  json: `{\n  "name": "deeptutor",\n  "private": true,\n  "count": 42,\n  "ok": false,\n  "list": [1, 2, 3]\n}\n`,
};

const THEMES = ["oneLight", "oneDark", "dracula"] as const;

/** Per-character colours of a rendered tree, using inline style inheritance. */
function charColors(root: Element, fallback: string): string[] {
  const colors: string[] = [];
  const walk = (node: Node, inherited: string) => {
    if (node.nodeType === Node.TEXT_NODE) {
      for (const char of Array.from(node.textContent ?? "")) {
        colors.push(char === "\n" ? inherited : inherited);
      }
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const style = (node as HTMLElement).style?.color;
    const own = style ? normalizeColor(style) : inherited;
    for (const child of Array.from(node.childNodes)) walk(child, own);
  };
  walk(root, fallback);
  return colors;
}

/** Normalise `#fff`, `rgb(...)`, `hsl(...)` in this environment-free way. */
function normalizeColor(value: string): string {
  const el = document.createElement("span");
  el.style.color = value;
  document.body.appendChild(el);
  const computed = getComputedStyle(el).color;
  el.remove();
  return computed === "" ? value : computed;
}

function chatColors(language: string, code: string, themeId: string): { colors: string[]; text: string } {
  const theme = getCodeBlockTheme(themeId);
  const markup = renderToStaticMarkup(
    createElement(PrismLight, {
      language,
      style: theme,
      PreTag: "pre",
      CodeTag: "code",
      wrapLongLines: false,
      showLineNumbers: false,
    } as never, code),
  );
  const host = document.createElement("div");
  host.innerHTML = markup;
  const codeEl = host.querySelector("code");
  if (!codeEl) throw new Error("chat renderer produced no <code> element");
  return {
    colors: charColors(codeEl, normalizeColor(themeForeground(theme as unknown as PrismStylesheet) ?? "#e5e7eb")),
    text: codeEl.textContent ?? "",
  };
}

function noteColors(themeId: string, language: string, code: string): { colors: string[]; text: string } {
  const theme = getCodeBlockTheme(themeId) as unknown as PrismStylesheet;
  setNotePrismStylesheet(theme);
  const editor = BlockNoteEditor.create({
    schema,
    extensions: [notePrismHighlight],
    initialContent: [{ type: "codeBlock", props: { language }, content: code }],
  });
  try {
    editor.mount(document.createElement("div"));
    const codeEl = editor.prosemirrorView?.dom.querySelector("pre > code");
    if (!codeEl) throw new Error("notes renderer produced no <code> element");
    return {
      colors: charColors(codeEl, normalizeColor(themeForeground(theme) ?? "#e5e7eb")),
      text: codeEl.textContent ?? "",
    };
  } finally {
    editor._tiptapEditor.destroy();
    setNotePrismStylesheet(null);
  }
}

describe("notes code blocks paint exactly what the chat renderer paints", () => {
  for (const themeId of THEMES) {
    for (const language of Object.keys(SAMPLES)) {
      it(`${language} / ${themeId}`, () => {
        const code = SAMPLES[language];
        const chat = chatColors(language, code, themeId);
        const note = noteColors(themeId, language, code);

        expect(chat.text).toBe(code);
        expect(note.text).toBe(code);
        expect(note.colors.length).toBe(code.length);
        // Guard against a vacuous comparison (everything falling back to one
        // colour): a real sample must use several token colours.
        expect(new Set(note.colors).size).toBeGreaterThan(2);
        expect(new Set(chat.colors).size).toBeGreaterThan(2);

        const mismatches = note.colors
          .map((color, index) => ({ index, note: color, chat: chat.colors[index] }))
          .filter(({ note: a, chat: b }) => a !== b);
        const first = mismatches
          .slice(0, 5)
          .map(({ index, note: a, chat: b }) => `${JSON.stringify(code[index])}@${index} notes=${a} chat=${b}`);
        expect(mismatches, `colour mismatches:\n${first.join("\n")}`).toEqual([]);
      });
    }
  }

  it("fails when the two sides use different themes (negative control)", () => {
    const code = SAMPLES.javascript;
    const chat = chatColors("javascript", code, "oneLight");
    const note = noteColors("dracula", "javascript", code);
    expect(note.colors).not.toEqual(chat.colors);
  });

  it("keeps every character painted when the language is unknown", () => {
    const code = "plain words\nsecond line\n";
    const chat = chatColors("text", code, "oneLight");
    const note = noteColors("oneLight", "text", code);
    expect(note.text).toBe(code);
    expect(note.colors).toEqual(chat.colors);
  });
});
