/**
 * Prism syntax highlighting for the code blocks of the notes (Co-Writer)
 * editor.
 *
 * The chat renderer paints code with react-syntax-highlighter, i.e. with the
 * refractor build of Prism and the exact stylesheet of the appearance theme.
 * The notes editor is a BlockNote/ProseMirror document, so the same colours are
 * re-applied here as inline text decorations computed from the very same
 * stylesheet - token colours therefore match the chat renderer by
 * construction instead of by hand-tuned CSS.
 *
 * Grammars are loaded on demand (`import('refractor/<language>')`), so a note
 * only pays for the languages it actually uses.
 */

import type { Node as ProseMirrorNode } from "prosemirror-model";
import { Plugin, PluginKey } from "prosemirror-state";
import { Decoration, DecorationSet } from "prosemirror-view";
import { refractor } from "refractor/core";
import { createExtension } from "@blocknote/core";

import { normaliseCodeBlockLanguage } from "./noteCodeBlock";
import { hasNotePrismGrammar, loadNotePrismGrammar } from "./notePrismLanguages";
import {
  collectTokenSpans,
  type HastNode,
  type PrismStylesheet,
  type TokenSpan,
  type TokenStyle,
} from "./notePrismTokens";

const CODE_BLOCK = "codeBlock";

/**
 * A fence typed *inside* a code block (```cpp + space) declares the language,
 * the way it is written in markdown. The fence is consumed and stored as the
 * block's `language` prop, so the block then behaves like one created by
 * BlockNote's own ```cpp input rule.
 */
/* The fence has to be alone on the first line (only the language, then spaces
   and either a newline or the end of the block), so typed code that merely
   starts with ``` is never eaten mid-word. */
const FENCE_IN_BLOCK = /^```([A-Za-z0-9_+#.-]*)(?:[ \t]*\n|[ \t]+$)/;

/** Languages the chat renderer leaves uncoloured. */
const PLAIN_LANGUAGES = new Set(["", "text", "txt", "plain", "plaintext", "none"]);

/**
 * refractor registers aliases (`py` -> `python`) inside each grammar module,
 * so they are unknown until that grammar is loaded. The table below is derived
 * from refractor 5.0.0's `lang/*.js` (`aliases` of every `displayName`).
 *
 * GENERATED REGION — the block between the `generated:prism-*` markers, written
 * by `node ./scripts/sync-note-prism-tables.mjs`; `npm run prism:tables:check`
 * fails when it drifts from the installed refractor.
 */
const LANGUAGE_ALIASES: Record<string, string> = Object.fromEntries(
  (
    // <generated:prism-aliases>
    "adoc:asciidoc,arm-asm:armasm,art:arturo,atom:markup,avdl:avro-idl," +
    "avs:avisynth,cfc:cfscript,cilk:cilkcpp,cilk-c:cilkc,cilk-cpp:cilkcpp," +
    "coffee:coffeescript,conc:concurnas,context:latex,cs:csharp," +
    "dns-zone:dns-zone-file,dockerfile:docker,dotnet:csharp,elisp:lisp," +
    "emacs:lisp,emacs-lisp:lisp,eta:ejs,g4:antlr4,gamemakerlanguage:gml," +
    "gawk:awk,gitignore:ignore,gni:gn,go-mod:go-module,gv:dot," +
    "hbs:handlebars,hgignore:ignore,hs:haskell,html:markup,idr:idris," +
    "ino:arduino,jinja2:django,js:javascript,kt:kotlin,kts:kotlin," +
    "kum:kumir,ld:linker-script,ly:lilypond,mathematica:wolfram," +
    "mathml:markup,md:markdown,moon:moonscript,mscript:powerquery," +
    "mustache:handlebars,n4jsd:n4js,nani:naniscript,nb:wolfram," +
    "npmignore:ignore,objc:objectivec,objectpascal:pascal,oscript:bsl," +
    "pbfasm:purebasic,pcode:peoplecode,plantuml:plant-uml,po:gettext," +
    "pq:powerquery,purs:purescript,px:pcaxis,py:python,qasm:openqasm," +
    "qs:qsharp,razor:cshtml,rb:ruby,rbnf:bnf,res:rescript,rkt:racket," +
    "robot:robotframework,rpy:renpy,rq:sparql,rss:markup," +
    "sclang:supercollider,sh:bash,sh-session:shell-session,shell:bash," +
    "shellsession:shell-session,shortcode:bbcode,sln:solution-file," +
    "smlnj:sml,sol:solidity,ssml:markup,svg:markup,t4:t4-cs,tex:latex," +
    "trickle:tremor,trig:turtle,troy:tremor,ts:typescript," +
    "tsconfig:typoscript,uc:unrealscript,url:uri,uscript:unrealscript," +
    "vb:visual-basic,vba:visual-basic,webidl:web-idl,webmanifest:json," +
    "wl:wolfram,xeoracube:xeora,xls:excel-formula,xlsx:excel-formula," +
    "xml:markup,yml:yaml"
    // </generated:prism-aliases>
  )
    .split(",")
    .filter(Boolean)
    .map((entry) => entry.split(":") as [string, string]),
);

/** Extra fence aliases Chat's `rich-code-languages.ts` registers beyond refractor's `.aliases`. */
const CHAT_LANGUAGE_ALIASES: Record<string, string> = {
  "c++": "cpp",
  cjs: "javascript",
  mjs: "javascript",
  zsh: "bash",
};

type StylesheetListener = () => void;

let stylesheet: PrismStylesheet | null = null;
let stylesheetVersion = 0;
/** Bumped whenever a grammar finishes loading, so cached spans are rebuilt. */
let grammarVersion = 0;
let showLineNumbers = false;
const stylesheetListeners = new Set<StylesheetListener>();

/**
 * Turn the line-number column on or off.
 *
 * The numbers are not part of the document: they are an attribute decoration
 * (`data-dt-numbers`) that the block stylesheet paints through `::before`.
 * Earlier attempts put the numbers in the editable text (ProseMirror widgets)
 * or in a sibling element of the node view; both made the browser attribute
 * characters typed at the start of a line to the wrong text node, moving them
 * to the end of the block. A decoration attribute cannot be edited or re-read.
 */
export function setNotePrismLineNumbers(enabled: boolean): void {
  if (enabled === showLineNumbers) return;
  showLineNumbers = enabled;
  // The decoration cache only keys on `version` + `grammar`; reuse one of them
  // so the next transaction rebuilds the decorations from scratch.
  grammarVersion += 1;
  for (const listener of stylesheetListeners) listener();
}

/** Point the highlighter at the stylesheet of the selected appearance theme. */
export function setNotePrismStylesheet(next: PrismStylesheet | null): void {
  if (next === stylesheet) return;
  stylesheet = next;
  stylesheetVersion += 1;
  for (const listener of stylesheetListeners) listener();
}

/** Version counter of the active stylesheet (bumped on every theme change). */
export function getNotePrismStylesheetVersion(): number {
  return stylesheetVersion;
}

const loadingGrammars = new Map<string, Promise<void>>();
const unsupportedGrammars = new Set<string>();

type GrammarLoader = (language: string) => Promise<unknown>;

const defaultGrammarLoader: GrammarLoader = (language) =>
  loadNotePrismGrammar(language) ?? Promise.reject(new Error(`No grammar for ${language}`));
let grammarLoader: GrammarLoader = defaultGrammarLoader;

/** Test seam: swap the on-demand grammar loader (`null` restores the default). */
export function setNotePrismGrammarLoader(loader: GrammarLoader | null): void {
  grammarLoader = loader ?? defaultGrammarLoader;
}

async function loadGrammar(language: string): Promise<boolean> {
  try {
    const loaded = (await grammarLoader(language)) as { default?: unknown };
    refractor.register((loaded.default ?? loaded) as Parameters<typeof refractor.register>[0]);
    return true;
  } catch {
    // Only mark languages that are genuinely absent from this build as
    // unsupported; transient chunk-load failures remain retryable.
    if (!hasNotePrismGrammar(language)) {
      unsupportedGrammars.add(language);
    }
    return false;
  }
}

/**
 * Make sure `language` is registered, kicking off an async load when needed.
 * Returns whether the grammar is available right now.
 */
function ensureGrammar(language: string): boolean {
  if (refractor.registered(language)) return true;
  if (unsupportedGrammars.has(language) || loadingGrammars.has(language)) return false;
  const pending = loadGrammar(language).then((loaded) => {
    loadingGrammars.delete(language);
    if (!loaded) return;
    grammarVersion += 1;
    for (const listener of stylesheetListeners) listener();
  });
  loadingGrammars.set(language, pending);
  return false;
}

/** Map the raw fence language (`py`, `cpp`, ``) to a refractor id. */
export function resolveNotePrismLanguage(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const language = raw.trim().toLowerCase();
  if (!language || PLAIN_LANGUAGES.has(language)) return null;
  const resolved = LANGUAGE_ALIASES[language] ?? CHAT_LANGUAGE_ALIASES[language] ?? language;
  if (refractor.registered(resolved)) return resolved;
  if (refractor.registered(language)) return language;
  return resolved;
}

/**
 * Whether a fence language has to render like plain text: either it is one of
 * the plain ids above, or this build has no grammar for it (` ```zig `). An
 * unknown language is not an error, it simply stays uncoloured and label-free,
 * exactly like the chat renderer keeps unknown fences monochrome.
 */
export function isNotePrismLanguagePlain(raw: unknown): boolean {
  const language = resolveNotePrismLanguage(raw);
  if (!language) return true;
  if (unsupportedGrammars.has(language)) return true;
  return !hasNotePrismGrammar(language);
}

/** Tokenise `text` and return the coloured ranges, or `[]` when not ready. */
export function tokeniseNoteCode(text: string, language: string): TokenSpan[] {
  if (!stylesheet || !text) return [];
  if (!ensureGrammar(language)) return [];
  try {
    const tree = refractor.highlight(text, language);
    return collectTokenSpans(tree.children as HastNode[], stylesheet);
  } catch {
    return [];
  }
}

function cssOf(style: TokenStyle): string {
  return Object.entries(style)
    .map(
      ([property, value]) =>
        `${property.replace(/[A-Z]/g, (character) => `-${character.toLowerCase()}`)}:${value}`,
    )
    .join(";");
}

type SpanCacheEntry = {
  spans: TokenSpan[];
  version: number;
  grammar: number;
};

export type NotePrismHighlightState = {
  decorations: DecorationSet;
  version: number;
  grammar: number;
  cache: WeakMap<ProseMirrorNode, SpanCacheEntry>;
};

export const notePrismHighlightKey = new PluginKey<NotePrismHighlightState>(
  "dt-note-prism-highlight",
);

const REFRESH = "refresh";

/** `"1\\n2\\n3"` for a three-line block: one number per source line. */
function lineNumbers(text: string): string {
  const count = text.split("\n").length;
  return Array.from({ length: count }, (_, index) => String(index + 1)).join("\n");
}

function buildDecorations(
  doc: ProseMirrorNode,
  previous?: WeakMap<ProseMirrorNode, SpanCacheEntry>,
): NotePrismHighlightState {
  const cache = new WeakMap<ProseMirrorNode, SpanCacheEntry>();
  const decorations: Decoration[] = [];
  const version = stylesheetVersion;
  const grammar = grammarVersion;

  doc.descendants((node, pos) => {
    if (node.type.name !== CODE_BLOCK || !node.isTextblock) return;
    const plain = isNotePrismLanguagePlain(node.attrs.language);
    const cached = previous?.get(node);
    let spans: TokenSpan[];
    let cacheable = true;
    if (cached && cached.version === version && cached.grammar === grammar) {
      spans = cached.spans;
    } else {
      const language = plain ? null : resolveNotePrismLanguage(node.attrs.language);
      if (language) {
        spans = tokeniseNoteCode(node.textContent, language);
        cacheable = refractor.registered(language);
      } else {
        spans = [];
      }
    }
    if (cacheable) {
      cache.set(node, { spans, version, grammar });
    }
    if (showLineNumbers) {
      decorations.push(
        Decoration.node(pos, pos + node.nodeSize, {
          "data-dt-numbers": lineNumbers(node.textContent),
        }),
      );
    }
    for (const span of spans) {
      decorations.push(
        Decoration.inline(pos + 1 + span.from, pos + 1 + span.to, {
          style: cssOf(span.style),
        }),
      );
    }
    return false;
  });

  return { decorations: DecorationSet.create(doc, decorations), version, grammar, cache };
}

export const notePrismHighlightPlugin = new Plugin<NotePrismHighlightState>({
  key: notePrismHighlightKey,
  state: {
    init: (_config, state) => buildDecorations(state.doc),
    apply: (tr, value) => {
      const refresh = tr.getMeta(notePrismHighlightKey) === REFRESH;
      if (
        !tr.docChanged &&
        !refresh &&
        value.version === stylesheetVersion &&
        value.grammar === grammarVersion
      ) {
        return value;
      }
      return buildDecorations(tr.doc, value.cache);
    },
  },
  props: {
    decorations: (state) => notePrismHighlightKey.getState(state)?.decorations ?? null,
  },
  view: (editorView) => {
    let destroyed = false;
    const refresh = () => {
      if (destroyed) return;
      editorView.dispatch(editorView.state.tr.setMeta(notePrismHighlightKey, REFRESH));
    };
    stylesheetListeners.add(refresh);
    return {
      destroy: () => {
        destroyed = true;
        stylesheetListeners.delete(refresh);
      },
    };
  },
});

export const noteCodeBlockFencePlugin = new Plugin({
  key: new PluginKey("dt-note-code-fence"),
  appendTransaction: (transactions, _oldState, newState) => {
    if (!transactions.some((transaction) => transaction.docChanged)) return null;
    const fences: { pos: number; length: number; language: string }[] = [];
    newState.doc.descendants((node, pos) => {
      if (node.type.name !== CODE_BLOCK || !node.isTextblock) return;
      if (normaliseCodeBlockLanguage(String(node.attrs.language ?? "")) !== "text") return;
      const match = FENCE_IN_BLOCK.exec(node.textContent);
      if (!match) return;
      fences.push({
        pos,
        length: match[0].length,
        language: normaliseCodeBlockLanguage(match[1]),
      });
    });
    if (!fences.length) return null;
    const transaction = newState.tr;
    for (const fence of fences) {
      const node = transaction.doc.nodeAt(fence.pos);
      if (!node) continue;
      transaction.setNodeMarkup(fence.pos, undefined, {
        ...node.attrs,
        language: fence.language,
      });
    }
    // Backwards, so the yet-undeleted fences keep their positions.
    for (let index = fences.length - 1; index >= 0; index -= 1) {
      const fence = fences[index];
      transaction.delete(fence.pos + 1, fence.pos + 1 + fence.length);
    }
    return transaction;
  },
});

export const notePrismHighlight = createExtension({
  key: "note-prism-highlight",
  prosemirrorPlugins: [notePrismHighlightPlugin, noteCodeBlockFencePlugin],
});
