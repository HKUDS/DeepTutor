import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { BlockNoteEditor, BlockNoteSchema, defaultBlockSpecs } from "@blocknote/core";
import { refractor } from "refractor/core";
import go from "refractor/go";
import javascript from "refractor/javascript";
import python from "refractor/python";
import rust from "refractor/rust";

import {
  isNotePrismLanguagePlain,
  notePrismHighlight,
  notePrismHighlightKey,
  resolveNotePrismLanguage,
  setNotePrismGrammarLoader,
  setNotePrismLineNumbers,
  setNotePrismStylesheet,
} from "@/features/notes/components/notePrismHighlight";
import { getCodeBlockTheme } from "@/components/common/code-block-themes";
import type { PrismStylesheet } from "@/features/notes/components/notePrismTokens";

const schema = BlockNoteSchema.create({ blockSpecs: defaultBlockSpecs });
const editors: BlockNoteEditor[] = [];

afterEach(() => {
  editors.splice(0).forEach((editor) => editor._tiptapEditor.destroy());
  setNotePrismGrammarLoader(null);
  setNotePrismLineNumbers(false);
  setNotePrismStylesheet(null);
});

beforeAll(() => {
  refractor.register(javascript);
  refractor.register(python);
});

const oneLight = getCodeBlockTheme("oneLight") as unknown as PrismStylesheet;
const oneDark = getCodeBlockTheme("oneDark") as unknown as PrismStylesheet;
const dracula = getCodeBlockTheme("dracula") as unknown as PrismStylesheet;

function mountCodeBlock(language: string, code: string): BlockNoteEditor {
  const editor = BlockNoteEditor.create({
    schema,
    extensions: [notePrismHighlight],
    initialContent: [{ type: "codeBlock", props: { language }, content: code }],
  });
  editors.push(editor);
  editor.mount(document.createElement("div"));
  return editor;
}

const paintedSpans = (editor: BlockNoteEditor): HTMLSpanElement[] =>
  Array.from(
    (editor.prosemirrorView?.dom.querySelectorAll("code span[style]") ?? []) as NodeListOf<HTMLSpanElement>,
  );

const styleSet = (editor: BlockNoteEditor): Set<string> =>
  new Set(paintedSpans(editor).map((span) => span.getAttribute("style") ?? ""));

describe("notes code block syntax highlighting", () => {
  it("paints token colours from the appearance theme", () => {
    setNotePrismStylesheet(oneLight);
    const code = "const answer = 42; // comment";
    const editor = mountCodeBlock("javascript", code);

    const spans = paintedSpans(editor);
    expect(spans.length).toBeGreaterThan(0);
    for (const span of spans) {
      expect(span.getAttribute("style")).toContain("color:");
    }
    // The document text itself must stay untouched by decorations.
    expect(editor.document[0].content).toEqual([
      expect.objectContaining({ text: code, type: "text" }),
    ]);
  });

  it("repaints when the theme changes", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("javascript", "const answer = 42;");
    const light = styleSet(editor);
    expect(light.size).toBeGreaterThan(0);

    setNotePrismStylesheet(dracula);
    const dark = styleSet(editor);
    expect(dark.size).toBeGreaterThan(0);
    expect(dark).not.toEqual(light);
  });

  it("leaves plain fences uncoloured", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "const answer = 42;");
    expect(paintedSpans(editor)).toHaveLength(0);
  });

  it("maps refractor and chat aliases onto their grammar", () => {
    expect(resolveNotePrismLanguage("yml")).toBe("yaml");
    expect(resolveNotePrismLanguage("objc")).toBe("objectivec");
    expect(resolveNotePrismLanguage("cpp")).toBe("cpp");
    expect(resolveNotePrismLanguage("c++")).toBe("cpp");
    expect(resolveNotePrismLanguage("zsh")).toBe("bash");
    expect(resolveNotePrismLanguage("mjs")).toBe("javascript");
    expect(resolveNotePrismLanguage("cjs")).toBe("javascript");
    expect(resolveNotePrismLanguage("")).toBeNull();
  });

  it("highlights a fence written with an alias", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("py", "def answer():\n    return 42");
    expect(paintedSpans(editor).length).toBeGreaterThan(0);
  });

  it("keeps blocks plain for languages refractor cannot highlight", async () => {
    setNotePrismStylesheet(oneLight);
    setNotePrismGrammarLoader(async () => {
      throw new Error("no grammar");
    });
    const editor = mountCodeBlock("notalanguage", "some text");
    await Promise.resolve();
    expect(paintedSpans(editor)).toHaveLength(0);
    expect(editor.document[0].type).toBe("codeBlock");
  });

  it("loads a grammar on demand and repaints afterwards", async () => {
    setNotePrismStylesheet(oneLight);
    setNotePrismGrammarLoader(async () => ({ default: rust }));
    const editor = mountCodeBlock("rust", "fn main() { let answer = 42; }");
    expect(paintedSpans(editor)).toHaveLength(0);

    await vi.waitFor(() => {
      expect(paintedSpans(editor).length).toBeGreaterThan(0);
    });
  });

  it("does not spin on a transient grammar load failure and retries on refresh", async () => {
    setNotePrismStylesheet(oneLight);
    let attempts = 0;
    let shouldFail = true;
    setNotePrismGrammarLoader(async () => {
      attempts += 1;
      if (shouldFail) throw new Error("chunk load failed");
      return { default: go };
    });

    const editor = mountCodeBlock("go", "func main() { answer := 42 }");
    for (let i = 0; i < 6; i += 1) {
      await Promise.resolve();
    }
    expect(attempts).toBe(1);
    expect(paintedSpans(editor)).toHaveLength(0);

    shouldFail = false;
    editor.prosemirrorView?.dispatch(
      editor.prosemirrorView.state.tr.setMeta(notePrismHighlightKey, "refresh"),
    );

    await vi.waitFor(() => {
      expect(attempts).toBe(2);
      expect(paintedSpans(editor).length).toBeGreaterThan(0);
    });
  });

  it("keeps the BlockNote block structure untouched", () => {
    setNotePrismStylesheet(oneLight);
    setNotePrismLineNumbers(true);
    const editor = mountCodeBlock("javascript", "const a = 1;\nconst b = 2;");
    const content = editor.prosemirrorView?.dom.querySelector(
      '.bn-block-content[data-content-type="codeBlock"]',
    );
    if (!content) throw new Error("no code block rendered");
    // Regression guard: an earlier implementation inserted a header element next
    // to <pre>, which broke selection inside the block.
    expect(content.children).toHaveLength(1);
    const pre = content.firstElementChild as HTMLElement;
    expect(pre.tagName).toBe("PRE");
    expect(pre.children).toHaveLength(1);
    const codeEl = pre.firstElementChild as HTMLElement;
    expect(codeEl.tagName).toBe("CODE");
    expect(Array.from(codeEl.querySelectorAll("*")).filter((el) => el.tagName !== "SPAN")).toEqual([]);
  });

  it("paints line numbers through a decoration attribute, not through markup", () => {
    setNotePrismStylesheet(oneLight);
    setNotePrismLineNumbers(true);
    const editor = mountCodeBlock("javascript", "const a = 1;\nconst b = 2;\nconst c = 3;");
    const view = editor.prosemirrorView!;
    // The decorations are rebuilt on the transaction that turns them on.
    view.dispatch(view.state.tr.setMeta("dt-numbers", true));
    const content = view.dom.querySelector('.bn-block-content[data-content-type="codeBlock"]');
    if (!content) throw new Error("no code block rendered");
    expect(content.getAttribute("data-dt-numbers")).toBe("1\n2\n3");
    // Numbers stay out of the document and out of the editable text.
    expect(view.state.doc.textContent).toBe("const a = 1;\nconst b = 2;\nconst c = 3;");
    expect(content.querySelector("code")?.textContent).toBe(
      "const a = 1;\nconst b = 2;\nconst c = 3;",
    );
  });

  it("renders an empty code block without extra markup", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("javascript", "");
    const content = editor.prosemirrorView?.dom.querySelector(
      '.bn-block-content[data-content-type="codeBlock"]',
    );
    if (!content) throw new Error("no code block rendered");
    expect(content.textContent).toBe("");
    expect(content.querySelectorAll("span")).toHaveLength(0);
  });
});

type CodeBlockView = { props: { language: string }; content: unknown };

/** The first block, narrowed to a code block (BlockNote's union is too wide). */
const firstBlock = (editor: BlockNoteEditor): CodeBlockView =>
  editor.document[0] as unknown as CodeBlockView;

/** Types text at the start of the first code block (a real PM transaction). */
function typeIntoFirstCodeBlock(editor: BlockNoteEditor, text: string): void {
  const view = editor.prosemirrorView;
  if (!view) throw new Error("editor is not mounted");
  let blockPos = -1;
  view.state.doc.descendants((node, pos) => {
    if (node.type.name !== "codeBlock") return;
    blockPos = pos;
    return false;
  });
  if (blockPos < 0) throw new Error("no code block in the document");
  view.dispatch(view.state.tr.insertText(text, blockPos + 1));
}

describe("notes code block language fences", () => {
  it("consumes a ```cpp fence typed inside the block", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(editor, "```cpp ");
    expect(firstBlock(editor).props.language).toBe("cpp");
    expect(editor.document[0].content).toEqual([]);
    expect(paintedSpans(editor)).toHaveLength(0);
  });

  it("keeps the code that follows the fence and highlights it", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(editor, "```py\nanswer = 42");
    const block = firstBlock(editor);
    expect(block.props.language).toBe("py");
    expect(block.content).toEqual([{ type: "text", text: "answer = 42", styles: {} }]);
    expect(paintedSpans(editor).length).toBeGreaterThan(0);
  });

  it("treats an unknown fence language like text", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(editor, "```notalanguage\nconst x = 1;");
    const block = firstBlock(editor);
    expect(block.props.language).toBe("notalanguage");
    expect(block.content).toEqual([{ type: "text", text: "const x = 1;", styles: {} }]);
    expect(paintedSpans(editor)).toHaveLength(0);
  });

  it("marks a plain fence and a known language differently", () => {
    setNotePrismStylesheet(oneLight);
    const plain = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(plain, "``` ");
    expect(firstBlock(plain).props.language).toBe("text");
    expect(paintedSpans(plain)).toHaveLength(0);
    const javascript = mountCodeBlock("javascript", "const a = 1;");
    expect(paintedSpans(javascript).length).toBeGreaterThan(0);
  });

  it("reports which languages render like text", () => {
    expect(isNotePrismLanguagePlain("")).toBe(true);
    expect(isNotePrismLanguagePlain("text")).toBe(true);
    expect(isNotePrismLanguagePlain("plaintext")).toBe(true);
    expect(isNotePrismLanguagePlain("notalanguage")).toBe(true);
    expect(isNotePrismLanguagePlain("nope-not-a-language")).toBe(true);
    expect(isNotePrismLanguagePlain("cpp")).toBe(false);
    expect(isNotePrismLanguagePlain("c++")).toBe(false);
    expect(isNotePrismLanguagePlain("py")).toBe(false);
    expect(isNotePrismLanguagePlain("javascript")).toBe(false);
  });

  it("does not eat a block that only starts with backticks", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(editor, "```cpp int x = 1;");
    const block = firstBlock(editor);
    expect(block.props.language).toBe("text");
    expect(block.content).toEqual([
      { type: "text", text: "```cpp int x = 1;", styles: {} },
    ]);
  });

  it("leaves ordinary code alone when no fence is typed", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("cpp", "printf(\"hi\");");
    expect(firstBlock(editor).props.language).toBe("cpp");
    expect(editor.document[0].content).toEqual([
      { type: "text", text: 'printf("hi");', styles: {} },
    ]);
  });

  it("does not consume a fence typed inside a non-plain code block", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("markdown", "");
    typeIntoFirstCodeBlock(editor, "```py\nprint(1)");
    const block = firstBlock(editor);
    expect(block.props.language).toBe("markdown");
    expect(block.content).toEqual([
      { type: "text", text: "```py\nprint(1)", styles: {} },
    ]);
  });

  it("normalises plain fence aliases to text", () => {
    setNotePrismStylesheet(oneLight);
    const editor = mountCodeBlock("text", "");
    typeIntoFirstCodeBlock(editor, "```plain\nhello");
    const block = firstBlock(editor);
    expect(block.props.language).toBe("text");
    expect(block.content).toEqual([
      { type: "text", text: "hello", styles: {} },
    ]);
  });
});
