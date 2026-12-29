/**
 * Cost of syntax highlighting inside the notes editor.
 *
 * The budget is deliberately generous so the test only catches structural
 * regressions (for example: re-tokenising the whole document on every
 * keystroke, or dropping the per-node cache), not machine noise. The measured
 * numbers are printed for the record.
 */

import { beforeAll, describe, expect, it, vi } from "vitest";
import { BlockNoteEditor, BlockNoteSchema, defaultBlockSpecs } from "@blocknote/core";
import { refractor } from "refractor/core";
import cpp from "refractor/cpp";
import javascript from "refractor/javascript";

import { getCodeBlockTheme } from "@/components/common/code-block-themes";
import {
  notePrismHighlight,
  setNotePrismStylesheet,
  tokeniseNoteCode,
} from "@/features/notes/components/notePrismHighlight";
import type { PrismStylesheet } from "@/features/notes/components/notePrismTokens";

const schema = BlockNoteSchema.create({ blockSpecs: defaultBlockSpecs });

beforeAll(() => {
  refractor.register(cpp);
  refractor.register(javascript);
  setNotePrismStylesheet(getCodeBlockTheme("oneDark") as unknown as PrismStylesheet);
});

function sampleCode(lines: number): string {
  return Array.from({ length: lines }, (_, index) => {
    const n = index + 1;
    return `  const value${n} = compute("item-${n}", ${n} + offset); // line ${n}`;
  }).join("\n");
}

function time(fn: () => void, runs: number): number {
  fn();
  const start = performance.now();
  for (let i = 0; i < runs; i += 1) fn();
  return (performance.now() - start) / runs;
}

describe("notes code block highlighting cost", () => {
  it("tokenises a large block quickly", () => {
    const code = sampleCode(200);
    const perRun = time(() => tokeniseNoteCode(code, "javascript"), 5);
    console.info(
      `[perf] tokenise ${code.length}B javascript: ${perRun.toFixed(2)}ms (${Math.round(code.length / 1024)}KB)`,
    );
    expect(perRun).toBeLessThan(50);
  });

  it("keeps keystrokes cheap", () => {
    const editor = BlockNoteEditor.create({
      schema,
      extensions: [notePrismHighlight],
      initialContent: [{ type: "codeBlock", props: { language: "javascript" }, content: sampleCode(50) }],
    });
    editor.mount(document.createElement("div"));
    const view = editor.prosemirrorView;
    if (!view) throw new Error("editor did not mount");

    const perKeystroke = time(() => {
      view.dispatch(view.state.tr.insertText("x", 40));
      // Force the next read of the decorations, as a paint would.
      void view.dom.textContent;
    }, 20);
    console.info(`[perf] keystroke rebuild (50 lines): ${perKeystroke.toFixed(2)}ms`);
    expect(perKeystroke).toBeLessThan(30);

    editor._tiptapEditor.destroy();
  });

  it("re-resolves cached decorations without re-tokenising", () => {
    const code = sampleCode(80);
    const editor = BlockNoteEditor.create({
      schema,
      extensions: [notePrismHighlight],
      initialContent: [{ type: "codeBlock", props: { language: "javascript" }, content: code }],
    });
    editor.mount(document.createElement("div"));
    const view = editor.prosemirrorView;
    if (!view) throw new Error("editor did not mount");

    const cold = time(() => {
      view.dispatch(view.state.tr.setMeta("dt-note-prism-highlight", "refresh"));
      void view.dom.textContent;
    }, 5);
    // Noop edits leave every node unchanged, so the cached spans must be reused
    // instead of re-tokenised.
    const warm = time(() => {
      view.dispatch(view.state.tr.insertText("", 30));
      void view.dom.textContent;
    }, 5);
    console.info(`[perf] refresh rebuild: ${cold.toFixed(2)}ms, noop edit: ${warm.toFixed(2)}ms`);
    expect(warm).toBeLessThan(cold * 2 + 5);

    editor._tiptapEditor.destroy();
  });

  it("reuses cached spans when edits before a code block shift its position", () => {
    const code = sampleCode(30);
    const editor = BlockNoteEditor.create({
      schema,
      extensions: [notePrismHighlight],
      initialContent: [
        { type: "paragraph", content: "intro" },
        { type: "codeBlock", props: { language: "javascript" }, content: code },
      ],
    });
    editor.mount(document.createElement("div"));
    const view = editor.prosemirrorView;
    if (!view) throw new Error("editor did not mount");

    const spy = vi.spyOn(refractor, "highlight");
    try {
      view.dispatch(view.state.tr.insertText("hello ", 2));
      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
      editor._tiptapEditor.destroy();
    }
  });
});
