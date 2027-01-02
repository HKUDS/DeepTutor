import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { BlockNoteEditor, BlockNoteSchema, defaultBlockSpecs } from "@blocknote/core";
import { refractor } from "refractor/core";
import cpp from "refractor/cpp";
import python from "refractor/python";

import { noteCodeBlock, normaliseCodeBlockLanguage } from "@/features/notes/components/noteCodeBlock";
import { notePrismHighlight, setNotePrismLineNumbers, setNotePrismStylesheet } from "@/features/notes/components/notePrismHighlight";
import { getCodeBlockTheme } from "@/components/common/code-block-themes";
import type { PrismStylesheet } from "@/features/notes/components/notePrismTokens";

const schema = BlockNoteSchema.create({
  blockSpecs: { ...defaultBlockSpecs, codeBlock: noteCodeBlock },
});

const editors: BlockNoteEditor[] = [];

afterEach(() => {
  editors.splice(0).forEach((editor) => editor._tiptapEditor.destroy());
  setNotePrismLineNumbers(false);
  setNotePrismStylesheet(null);
});

beforeAll(() => {
  refractor.register(cpp);
  refractor.register(python);
});

const oneLight = getCodeBlockTheme("oneLight") as unknown as PrismStylesheet;

function mountCodeBlock(language: string, code: string): BlockNoteEditor {
  const editor = BlockNoteEditor.create({
    schema,
    extensions: [notePrismHighlight],
    initialContent: [{ type: "codeBlock", props: { language }, content: code }],
  });
  editor.mount(document.createElement("div"));
  editors.push(editor);
  return editor;
}

type CodeBlockView = { props: { language: string }; content: unknown };

/** The first block, narrowed to a code block (BlockNote's union is too wide). */
const firstBlock = (editor: BlockNoteEditor): CodeBlockView =>
  editor.document[0] as unknown as CodeBlockView;

function band(editor: BlockNoteEditor): HTMLElement | null {
  return (editor.prosemirrorView?.dom.querySelector(".dt-code-header") ?? null) as HTMLElement | null;
}

function languageInput(editor: BlockNoteEditor): HTMLInputElement {
  const input = editor.prosemirrorView?.dom.querySelector(".dt-code-header__input");
  if (!(input instanceof HTMLInputElement)) throw new Error("no language input rendered");
  return input;
}

function typeAndCommit(editor: BlockNoteEditor, value: string): void {
  const input = languageInput(editor);
  input.value = value;
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
}

function paintedSpans(editor: BlockNoteEditor): HTMLElement[] {
  return Array.from(
    (editor.prosemirrorView?.dom.querySelectorAll("code span[style]") ?? []) as NodeListOf<HTMLElement>,
  );
}

describe("notes code block language band", () => {
  it("shows the band on a fresh plain block", () => {
    const editor = mountCodeBlock("text", "hello");
    expect(band(editor)).not.toBeNull();
    expect(languageInput(editor).value).toBe("text");
    expect(firstBlock(editor).props.language).toBe("text");
  });

  it("keeps BlockNote's block shape (band + pre) and hides its select", () => {
    const editor = mountCodeBlock("text", "hello");
    const content = editor.prosemirrorView?.dom.querySelector(".bn-block-content[data-content-type='codeBlock']");
    expect(content).not.toBeNull();
    expect(Array.from(content!.children).map((child) => child.tagName)).toEqual(["DIV", "PRE"]);
    // Line numbers are a decoration attribute the stylesheet paints, not DOM.
    expect(content!.querySelector(".dt-code-gutter")).toBeNull();
    expect(content!.querySelector("select")).toBeNull();
    const pre = content!.querySelector("pre")!;
    expect(pre.children).toHaveLength(1);
    expect(pre.firstElementChild?.tagName).toBe("CODE");
  });

  it("numbers the lines through a decoration attribute, never through text", () => {
    const editor = mountCodeBlock("text", "alpha\nbeta\ngamma");
    setNotePrismLineNumbers(true);
    const content = () =>
      editor.prosemirrorView?.dom.querySelector(".bn-block-content[data-content-type='codeBlock']");
    // ProseMirror decorations land on the next transaction; nudge one.
    editor.prosemirrorView?.dispatch(editor.prosemirrorView.state.tr.setMeta("dt-numbers", true));
    expect(content()?.getAttribute("data-dt-numbers")).toBe("1\n2\n3");
    // The numbers never enter the document text.
    expect(editor.document[0].content).toEqual([
      expect.objectContaining({ text: "alpha\nbeta\ngamma", type: "text" }),
    ]);
  });

  it("keeps the browser spell-checker out of the code", () => {
    const editor = mountCodeBlock("cpp", "vector<int> vctr;");
    const code = editor.prosemirrorView?.dom.querySelector("pre > code");
    expect(code?.getAttribute("spellcheck")).toBe("false");
    expect(code?.getAttribute("autocorrect")).toBe("off");
    expect(code?.getAttribute("autocapitalize")).toBe("off");
    expect(code?.getAttribute("data-gramm")).toBe("false");
    expect(code?.getAttribute("data-gramm_editor")).toBe("false");
    // Only the code block opts out: the editable root still checks prose.
    expect(editor.prosemirrorView?.dom.hasAttribute("spellcheck")).toBe(false);
  });

  it("commits the typed language and highlights with it", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "int main() { return 0; }");
    expect(paintedSpans(editor)).toHaveLength(0);

    typeAndCommit(editor, "CPP");

    expect(firstBlock(editor).props.language).toBe("cpp");
    expect(paintedSpans(editor).length).toBeGreaterThan(0);
    expect(new Set(paintedSpans(editor).map((span) => span.style.color)).size).toBeGreaterThan(1);
  });

  it("keeps an unknown language but renders it like plain text", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "const value = 1;");

    typeAndCommit(editor, "zork");

    expect(firstBlock(editor).props.language).toBe("zork");
    expect(paintedSpans(editor)).toHaveLength(0);
  });

  it("normalises empty and plain input to text", () => {
    const editor = mountCodeBlock("python", "print(1)");

    typeAndCommit(editor, "   ");

    expect(firstBlock(editor).props.language).toBe("text");
    expect(languageInput(editor).value).toBe("text");
  });

  it("restores the previous language on Escape", () => {
    const editor = mountCodeBlock("python", "print(1)");
    const input = languageInput(editor);

    input.value = "cobol";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));

    expect(firstBlock(editor).props.language).toBe("python");
    expect(languageInput(editor).value).toBe("python");
  });

  it("commits on blur", () => {
    const editor = mountCodeBlock("text", "print(1)");
    const input = languageInput(editor);

    input.value = "python";
    input.dispatchEvent(new FocusEvent("blur"));

    expect(firstBlock(editor).props.language).toBe("python");
  });

  it("normalises handwritten language values", () => {
    expect(normaliseCodeBlockLanguage("  Py ")).toBe("py");
    expect(normaliseCodeBlockLanguage("")).toBe("text");
    expect(normaliseCodeBlockLanguage("plain")).toBe("text");
  });
});
