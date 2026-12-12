import { createCodeBlockSpec } from "@blocknote/core";

/**
 * BlockNote code blocks only show a language dropdown when the spec is given a
 * language list, and that dropdown is an invisible `<select>` floating over the
 * block. Notes need the language to be visible *and* editable, so this spec
 * keeps BlockNote's own code block (same `pre > code` content DOM, same fence
 * parsing, same `.bn-block-content[data-language]` wrapper) and adds an always
 * visible band with a plain text input.
 *
 * The band is a sibling of `pre` and lives inside the block's DOM-only wrapper,
 * so ProseMirror treats it as foreign markup and never re-parses its content:
 * keystrokes in the input cannot mutate the document, `Enter`/blur commits the
 * language through `editor.updateBlock`.
 *
 * The block's content DOM also opts out of the browser spell-checker; see the
 * comment next to `contentDOM.spellcheck` in `renderNoteCodeBlock`.
 */

const PLAIN_LANGUAGES = new Set(["", "text", "txt", "plain", "plaintext", "none"]);

/** Mirrors the chat renderer: an empty or plain language falls back to `text`. */
export function normaliseCodeBlockLanguage(value: string): string {
  const language = value.trim().toLowerCase();
  return !language || PLAIN_LANGUAGES.has(language) ? "text" : language;
}

const baseSpec = createCodeBlockSpec();

type SpecRender = NonNullable<(typeof baseSpec)["implementation"]["render"]>;

const renderCodeBlock = baseSpec.implementation.render as SpecRender;

/**
 * Upstream coupling to know about: `implementation.render` is internal API and
 * `this`-bound. It reads {@link BlockNoteRenderContext} off `this` to build the
 * `.bn-block-content` wrapper, so it must be invoked with `Function#call`
 * (calling `renderCodeBlock(block, editor)` drops every `data-*` attribute and
 * silently unstyles notes code blocks). `tests/note-code-block-language.spec.ts`
 * asserts the resulting DOM structure, which fails loudly if a BlockNote upgrade
 * changes this contract.
 */

/**
 * Wraps BlockNote's rendered block: the wrapper (`.bn-block-content` plus its
 * `data-content-type` / `data-language` attributes) comes from the stock
 * renderer, so the note stylesheet keeps matching it.
 */
const renderNoteCodeBlock: SpecRender = function (
  this: ThisParameterType<SpecRender>,
  block,
  editor,
) {
  // The stock renderer is `this`-bound: it needs BlockNote's render context
  // (blockContentDOMAttributes, renderType, props) to build the wrapper.
  const rendered = renderCodeBlock.call(this, block, editor);
  const currentLanguage = (): string => String(block.props.language ?? "text");

  // Browsers spell-check every contenteditable text by default, so identifiers
  // and half-typed words inside code blocks get red squiggles. Code is not
  // prose: turn spell-check off on the block's content DOM (the <code>
  // element) instead of on the editor root, so paragraphs, headings and lists
  // keep checking normally. `autocorrect` / `autocapitalize` cover the mobile
  // keyboards that rewrite identifiers on the fly.
  const contentDOM = rendered.contentDOM;
  if (contentDOM != null) {
    contentDOM.setAttribute("spellcheck", "false");
    contentDOM.setAttribute("autocorrect", "off");
    contentDOM.setAttribute("autocapitalize", "off");
    // Grammarly and similar extensions paint their own underlines and ignore
    // `spellcheck`; these two attributes are their documented opt-out.
    contentDOM.setAttribute("data-gramm", "false");
    contentDOM.setAttribute("data-gramm_editor", "false");
  }

  const header = document.createElement("div");
  header.className = "dt-code-header";
  header.contentEditable = "false";

  const input = document.createElement("input");
  input.className = "dt-code-header__input";
  input.type = "text";
  input.value = currentLanguage();
  input.spellcheck = false;
  input.autocomplete = "off";
  // Deliberately not translated: the label only names the field for screen
  // readers, and the app ships 13 locales that `npm run i18n:parity` requires to
  // stay key-identical. Revisit if the band ever grows visible copy.
  input.setAttribute("aria-label", "Code language");
  input.placeholder = "text";
  if (!editor.isEditable) input.readOnly = true;

  const commit = () => {
    if (!editor.isEditable) return;
    const next = normaliseCodeBlockLanguage(input.value);
    input.value = next;
    if (next !== currentLanguage()) {
      editor.updateBlock(block.id, { props: { language: next } });
    }
  };

  const onKeyDown = (event: KeyboardEvent) => {
    // Keep editor shortcuts (bold, block menu, …) out of the language field.
    event.stopPropagation();
    if (event.key === "Enter") {
      event.preventDefault();
      commit();
      input.blur();
    } else if (event.key === "Escape") {
      event.preventDefault();
      input.value = currentLanguage();
      input.blur();
    }
  };

  input.addEventListener("keydown", onKeyDown);
  input.addEventListener("blur", commit);
  header.appendChild(input);

  // Line numbers are painted by the block stylesheet from a decoration
  // attribute (see `setNotePrismLineNumbers`), so the node view stays exactly
  // `header + pre`: no extra element ProseMirror could mistake for content.
  const dom = rendered.dom;
  dom.insertBefore(header, dom.firstChild);

  return {
    ...rendered,
    destroy: () => {
      input.removeEventListener("keydown", onKeyDown);
      input.removeEventListener("blur", commit);
      rendered.destroy?.();
    },
  };
};

export const noteCodeBlock = {
  ...baseSpec,
  implementation: { ...baseSpec.implementation, render: renderNoteCodeBlock },
};
