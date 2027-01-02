/**
 * Turn the maths an LLM actually writes into the maths remark-math can parse.
 *
 * Nothing in the product tells a model which delimiters to use, so one answer
 * arrives as `$x$`, the next as `\(x\)`, the next with the formula in a code
 * span, and the next with no delimiters at all. remark-math only understands
 * `$...$` and `$$...$$`, so everything else reached the reader as raw source —
 * "the LaTeX didn't render". At the same time remark-math's `$` rule is loose
 * enough to swallow prose ("$5 and $10" renders as one formula, both dollar
 * signs gone), which is the same bug seen from the other side — "the $$ got
 * eaten".
 *
 * This module is the single place that reconciles the two. It runs before the
 * markdown parser and leaves behind only `$...$` / `$$...$$` spans remark-math
 * will read the way the writer meant, with every other `$` escaped so it stays
 * a dollar sign.
 *
 * Everything here is deliberately conservative: code blocks and code spans are
 * masked before any rewrite, a bare fragment is only wrapped when every
 * backslash token in it is a control sequence KaTeX knows, and an ambiguous
 * `$` is left as text rather than guessed into a formula.
 */

import { fromMarkdown } from "mdast-util-from-markdown";
import type { Nodes } from "mdast";
import { KATEX_COMMANDS, isKnownLatexCommand, isMathTriggerCommand } from "./latex-commands";

import { mapMarkdownProse } from "./markdown-fences";

const INLINE_CODE_SPAN_RE = /(`+)([^`\n]+?)\1/g;
// `$$...$$` first so a display span is never split into two inline ones.
// Escaped dollars (`\$`, written by `escapeStrayDollars`) are literal text,
// not delimiters. Without the lookbehind, a body escaped on one pass was
// re-read as math by the masking pass and split into new, invalid spans.
const MATH_SPAN_RE =
  /(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$|(?<!\\)\$(?!\s)(?:\\.|[^$\n])*?(?<!\s)(?<!\\)\$/g;
const CJK_RE =
  /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]|[，。、；：？！（）《》「」【】…—]/u;
const LATEX_STRUCTURE_RE = /\\[a-zA-Z]+|[\^_]|\\\\/;
// Function names a writer may legitimately spell out inside a formula.
const MATH_WORDS = new Set([
  "sin",
  "cos",
  "tan",
  "cot",
  "sec",
  "csc",
  "log",
  "ln",
  "exp",
  "lim",
  "max",
  "min",
  "sup",
  "inf",
  "det",
  "dim",
  "gcd",
  "lcm",
  "mod",
  "arg",
  "argmax",
  "argmin",
]);
// Statistics and linear-algebra names. `Var(X)` and `Cov(X, Y)` are ordinary
// prose to the Latin-word heuristic unless these are known, which used to make
// `escapeStrayDollars` turn `$Var(N)$` back into literal source. Most are also
// English words or keywords ("$52k mean, $48k median", `var x = 1`), so they
// only count when written as a call.
const FUNCTION_NAMES = new Set([
  "var",
  "cov",
  "corr",
  "std",
  "sd",
  "mean",
  "median",
  "mode",
  "prob",
  "pdf",
  "cdf",
  "pmf",
  "mgf",
  "rank",
  "tr",
  "trace",
  "span",
  "ker",
  "deg",
]);

/** Is every Latin word of at least `minLength` letters in `value` maths? */
function wordsAreMath(
  value: string,
  minLength: number,
  allow: (word: string) => boolean = () => false,
): boolean {
  for (const match of value.matchAll(/[A-Za-z]+/g)) {
    const word = match[0];
    if (word.length < minLength) continue;
    const name = word.toLowerCase();
    if (MATH_WORDS.has(name) || allow(word)) continue;
    // Actuarial notation calls these with brackets (`Var[X]`, `Cov[X, Y]`),
    // and a bracket is just as reliable a sign of a call as a parenthesis.
    const called = /^\s*[(\[]/.test(value.slice(match.index + word.length));
    if (FUNCTION_NAMES.has(name) && called) continue;
    return false;
  }
  return true;
}

// ---------------------------------------------------------------------------
// masking
// ---------------------------------------------------------------------------

// A printable sentinel rather than a control character: masked text passes
// through regexes, `split`/`join` and (during debugging) the console, and a
// stray placeholder is legible in the output instead of invisible.
const MASK_PREFIX = "@@DTMASK";
const MASK_SUFFIX = "@@";

type Mask = {
  masked: string;
  restore: (value: string) => string;
};

function maskSpans(content: string, regex: RegExp, label: string): Mask {
  const spans: string[] = [];
  const masked = content.replace(regex, (match) => {
    spans.push(match);
    return `${MASK_PREFIX}${label}${spans.length - 1}${MASK_SUFFIX}`;
  });
  const placeholder = new RegExp(
    `${MASK_PREFIX}${label}(\\d+)${MASK_SUFFIX}`,
    "g",
  );
  return {
    masked,
    restore: (value: string) =>
      value.replace(placeholder, (_m, idx: string) => spans[Number(idx)] ?? ""),
  };
}

// ---------------------------------------------------------------------------
// is this maths?
// ---------------------------------------------------------------------------

/** Every `\word` in the fragment is a control sequence KaTeX understands. */
function commandsAreKnown(fragment: string): boolean {
  for (const match of fragment.matchAll(/\\([a-zA-Z]+)/g)) {
    if (!isKnownLatexCommand(match[1])) return false;
  }
  return true;
}

function hasTriggerCommand(fragment: string): boolean {
  for (const match of fragment.matchAll(/\\([a-zA-Z]+)/g)) {
    if (isMathTriggerCommand(match[1])) return true;
  }
  return false;
}

function bracesBalanced(fragment: string): boolean {
  let depth = 0;
  for (let i = 0; i < fragment.length; i += 1) {
    if (fragment[i] === "\\") {
      i += 1;
      continue;
    }
    if (fragment[i] === "{") depth += 1;
    else if (fragment[i] === "}") {
      depth -= 1;
      if (depth < 0) return false;
    }
  }
  return depth === 0;
}

/**
 * Would this body, if it were between delimiters, be a formula rather than
 * prose that happens to sit between two dollar signs?
 *
 * `tight` is remark-math's own shape test (no space just inside the
 * delimiters). A loose body has to work harder to be believed, because a loose
 * `$` is overwhelmingly currency.
 */
function plausibleMathBody(body: string, tight: boolean): boolean {
  const value = body.trim();
  if (!value || value.length > 400 || value.includes("\n\n")) return false;
  if (value.includes(MASK_PREFIX)) return false;

  // Real LaTeX structure settles it, either way round — except that a body
  // whose braces never close is not a formula any renderer can show. That is
  // what a reply cut at the output limit mid-argument looks like after the
  // continuation repeats the formula prefix (`$E(L_1)=\dfrac{$E(L_1)=…`):
  // KaTeX gets an argument-less `\dfrac{` and paints one red error across the
  // line. Treat it as prose so the dollars are escaped and the readable text
  // survives; a span that closes its braces later is re-evaluated next render.
  if (LATEX_STRUCTURE_RE.test(value)) {
    return commandsAreKnown(value) && bracesBalanced(value);
  }

  // `$5-$10`: the closing dollar follows the operator of a price range, not a
  // formula that was never finished.
  if (/[+\-*/]$/.test(value)) return false;

  // A price followed by a currency word (`$5 USD + TAX OR $10 USD + TAX.`) is
  // prose even when the currency words are uppercase abbreviations and the
  // connector is capitalised. The body starts with an amount and a currency
  // token, not notation.
  if (/^\d[\d.,]*\s+[A-Za-z]{2,}(?:\s|[+\-*/]|$)/.test(value)) return false;

  if (CJK_RE.test(value)) {
    // "速度 = 路程/时间" is a formula a Chinese tutor writes; "5 和 " is the gap
    // between two prices. Require the shape of an equation, tightly delimited,
    // and keep it short.
    return tight && value.length <= 40 && /[=+\-*/<>]/.test(value);
  }

  // A bare abbreviation the writer put in dollars (`$MSE$`, `$RMSE$`, `$AIC$`,
  // `$MSE(x)$`) is notation, not prose. It has no lowercase word for
  // `wordsAreMath` to recognise and no `\word` for the structure test to
  // settle, so the opening dollar used to be escaped and the abbreviation
  // reached the reader as raw source. A phrase of capitalised words still has
  // spaces in it, which keeps `$THIS IS PROSE$` on the prose side.
  if (/^[A-Z]{2,6}(?:\s*\([^()]*\))?$/.test(value)) return true;

  // Several abbreviations joined by operators (`$SST=SSE+SSR$`,
  // `$GDP=C+I+G+NX$`) are an identity, not a sentence. They can also sit next
  // to one-letter variables: `$SST/(n-1)=0.148/4=0.037$` mixes an uppercase
  // abbreviation with lowercase `n`/`k`. Check from two letters so a short
  // lowercase connector is still prose: the three-letter word test below would
  // skip `or` in `$5 USD + TAX or $10 USD + TAX`, and those currency dollars
  // must stay escaped. Returning only on success lets a body made of short
  // variables (`$xy + z$`) fall through to that ordinary word test.
  if (
    /[=+\-*/<>]/.test(value) &&
    /^[A-Za-z0-9\s()[\]{}.,:;'!+\-*/=<>\\^_]+$/.test(value) &&
    wordsAreMath(value, 2, (word) => /^[A-Z]{2,6}$/.test(word))
  ) {
    return true;
  }

  // Length is evidence of prose, not of notation. A list of numbers joined by
  // commas and control spaces (`$120,\ 145,\ …\ 340$`) has no word for
  // `wordsAreMath` to judge and no `\word` for the structure test to settle,
  // so the bound was the only thing rejecting a formula KaTeX renders fine.
  // Only the word fallback below still needs it: the notation branches above
  // have already settled the question, so an identity such as
  // `$SST=SSE+SSR+…$` is not made prose by being long.
  if (value.length > 60 && (CJK_RE.test(value) || /\p{L}/u.test(value))) {
    return false;
  }

  // Latin prose gives itself away with words. `x + y`, `f(x)` and `E = mc` are
  // all formulas; "5 and the value of " is not.
  return wordsAreMath(value, 3);
}

/**
 * Tighten a loose formula body without leaving a backslash on the closing
 * delimiter's doorstep.
 *
 * `\ ` is LaTeX's control space, not padding. Trimming it from `$\psi(0)=\ $`
 * leaves `\psi(0)=\`, whose final backslash escapes the closing `$`, so the
 * span never closes and the rest of the line is read as source. Restore the
 * control space and close it with an empty group (`\ {}`): the space still
 * renders, while the closing delimiter follows `}`, so the span stays tight
 * and our own masking regex can see it.
 */
function tightenInlineMathBody(body: string): string {
  const trimmed = body.trim();
  const trailingBackslashes = trimmed.match(/\\+$/)?.[0].length ?? 0;
  return trailingBackslashes % 2 === 1 ? `${trimmed} {}` : trimmed;
}

/**
 * Does the body of a learner's `$...$` pair read as a formula?
 *
 * Exposes the same currency/prose heuristics assistant markdown goes through,
 * so the opt-in user-message renderer does not grow a second parser.
 */
export function looksLikeInlineMathBody(body: string): boolean {
  const tight = !/^\s/.test(body) && !/\s$/.test(body);
  return plausibleMathBody(body, tight);
}

/**
 * `A+BC=(A+B)(A+C)` — an expression with no LaTeX command in it at all, so
 * nothing in the string itself distinguishes maths from a line of code.
 *
 * Only consulted when the surrounding document already contains real maths:
 * in a page about Boolean algebra a backticked `A + AB = A` is a formula, and
 * leaving it in a monospace box next to three rendered siblings looks more
 * broken than leaving all four unrendered.
 */
function looksLikePlainMathExpression(value: string): boolean {
  if (value.length > 60) return false;
  if (!/^[A-Za-z0-9+\-*/=^_(){}[\]., <>|']+$/.test(value)) return false;
  if (!/[+\-*/=]/.test(value)) return false;
  // Operators that only exist in programming languages.
  if (/[=!<>]=|=>|->|&&|\|\||\+\+|--|\/\//.test(value)) return false;
  // `a[i]` is a subscript in code; maths writes `a_i`.
  if (/\[[A-Za-z_][A-Za-z0-9_]*\]/.test(value)) return false;
  // `MAX_LEN` is an identifier; `a_1` is a subscript.
  if (/[A-Za-z]{2,}_[A-Za-z]{2,}/.test(value)) return false;

  // Multi-letter runs are variables juxtaposed for multiplication (`AB`, `BCD`)
  // or named functions — never lowercase words like `npm run dev`.
  return wordsAreMath(
    value,
    2,
    (word) => word.length <= 4 && word === word.toUpperCase(),
  );
}

/** A code span whose contents are a formula, not code. */
function backtickedLatex(inner: string, mathContext: boolean): string | null {
  const value = inner.trim();
  if (!value || value.includes(MASK_PREFIX)) return null;

  // The model wrapped an already-delimited formula in backticks.
  const displayWrapped = /^\$\$([\s\S]+)\$\$$/.exec(value);
  if (displayWrapped) return `$$${tightenInlineMathBody(displayWrapped[1])}$$`;
  const inlineWrapped = /^\$([^$]+)\$$/.exec(value);
  if (inlineWrapped) return `$${tightenInlineMathBody(inlineWrapped[1])}$`;

  // Bare LaTeX in a code span — `\overline{A+B}=\bar{A}\bar{B}`. Demanding a
  // trigger command keeps `$PATH`, `npm run dev` and `a[i] = b` as code.
  if (value.includes("$")) return null;
  if (!hasTriggerCommand(value)) {
    return mathContext && looksLikePlainMathExpression(value)
      ? `$${tightenInlineMathBody(value)}$`
      : null;
  }
  if (!commandsAreKnown(value) || !bracesBalanced(value)) return null;
  return `$${tightenInlineMathBody(value)}$`;
}

// ---------------------------------------------------------------------------
// delimiter conversion
// ---------------------------------------------------------------------------

/**
 * `\\(x\\)` — a JSON escape that survived one decode too few. Only rewritten
 * when both halves are doubled, so a genuine `\\` line break is left alone.
 */
function normalizeDoubledDelimiters(text: string): string {
  let result = text;
  if (/\\\\\(/.test(result) && /\\\\\)/.test(result)) {
    result = result.replace(/\\\\([()])/g, "\\$1");
  }
  if (/\\\\\[/.test(result) && /\\\\\]/.test(result)) {
    result = result.replace(/\\\\([[\]])/g, "\\$1");
  }
  return result;
}

/**
 * `\[` and `\]` are also CommonMark's escapes for literal square brackets, so
 * a bare reference marker `\[1\]` arrives looking exactly like display math.
 * Demand more than a plausible body: real structure, or at least an operator
 * joining two terms.
 */
function looksLikeDisplayMath(body: string): boolean {
  if (!plausibleMathBody(body, true)) return false;
  if (LATEX_STRUCTURE_RE.test(body)) return true;
  return /[=+\-*/<>]/.test(body) && /[A-Za-z0-9]/.test(body);
}

function convertBracketDelimiters(text: string): string {
  return text.replace(/\\\[([\s\S]*?)\\\]/g, (match, expr: string) => {
    const body = expr.trim();
    if (!looksLikeDisplayMath(body)) return match;
    return `\n$$\n${body}\n$$\n`;
  });
}

function convertParenDelimiters(text: string): string {
  return text
    .split("\n")
    .map((line) => {
      // Inside a table row a greedy `\(a | b\)` would merge two cells.
      const pattern = /^\s*\|/.test(line)
        ? /\\\(([^\n|]*?)\\\)/g
        : /\\\(([^\n]*?)\\\)/g;
      return line.replace(pattern, (match, expr: string) => {
        const body = expr.trim();
        if (!body || body.includes("$")) return match;
        return `$${tightenInlineMathBody(body)}$`;
      });
    })
    .join("\n");
}

// ---------------------------------------------------------------------------
// bare LaTeX
// ---------------------------------------------------------------------------

const MATH_PUNCTUATION = new Set([
  "+",
  "-",
  "*",
  "/",
  "=",
  "^",
  "_",
  "<",
  ">",
  "(",
  ")",
  "[",
  "]",
  ",",
  ".",
  "!",
  "'",
  ":",
  ";",
]);

/**
 * After a space, does the formula continue? An operator, a digit, a control
 * sequence or a lone variable keeps it going; an English word ends it, so
 * `\alpha is large` wraps only `\alpha`.
 */
function continuesAfterSpace(line: string, spaceIndex: number): boolean {
  const next = line[spaceIndex + 1];
  if (!next) return false;
  if (next === "\\") {
    const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(spaceIndex + 1));
    return !cmd || isKnownLatexCommand(cmd[1]);
  }
  if (/[0-9]/.test(next)) return true;
  if ("+-*/=^_<>".includes(next)) return true;
  if (/[A-Za-z]/.test(next)) {
    const after = line[spaceIndex + 2];
    return !after || !/[A-Za-z]/.test(after);
  }
  return false;
}

function scanFragmentEnd(
  line: string,
  start: number,
  stopAtPipe: boolean,
): number {
  let i = start;
  let depth = 0;

  while (i < line.length) {
    const ch = line[i];

    if (ch === "\\") {
      const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(i));
      if (cmd) {
        if (!isKnownLatexCommand(cmd[1])) break;
        i += cmd[0].length;
        continue;
      }
      // `\{`, `\\`, `\,` — an escaped single character.
      if (i + 1 >= line.length) break;
      i += 2;
      continue;
    }

    if (ch === "{") {
      depth += 1;
      i += 1;
      continue;
    }
    if (ch === "}") {
      if (depth === 0) break;
      depth -= 1;
      i += 1;
      continue;
    }

    // Inside a group anything goes — `\text{速度}` is legitimate.
    if (depth > 0) {
      if (ch === "`" || ch === "$" || ch === "|" || ch === "@") break;
      i += 1;
      continue;
    }

    if (/[A-Za-z0-9]/.test(ch) || MATH_PUNCTUATION.has(ch)) {
      i += 1;
      continue;
    }
    if (ch === "|") {
      if (stopAtPipe) break;
      i += 1;
      continue;
    }
    if (ch === " ") {
      if (!continuesAfterSpace(line, i)) break;
      i += 1;
      continue;
    }
    break;
  }

  if (depth !== 0) return start;
  // Trailing sentence punctuation belongs to the prose, not the formula.
  while (i > start && " ,.;:!".includes(line[i - 1])) i -= 1;
  return i;
}

/** `2\pi` — a coefficient written straight onto the command. */
function scanFragmentStart(line: string, commandIndex: number): number {
  let i = commandIndex;
  while (i > 0 && /[0-9]/.test(line[i - 1])) i -= 1;
  return i;
}

/** Look up group and script context once, including for backtracked starts. */
function blockedFragmentStarts(line: string): Uint8Array {
  const blocked = new Uint8Array(line.length);
  let depth = 0;
  let previous = "";
  let escaped = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    blocked[i] = Number(depth > 0 || previous === "^" || previous === "_");
    if (!escaped && ch === "{") depth += 1;
    if (!escaped && ch === "}") depth = Math.max(0, depth - 1);
    if (ch !== " " && ch !== "\t") previous = escaped ? "" : ch;
    escaped = !escaped && ch === "\\";
  }
  return blocked;
}

function wrapBareLatexInLine(line: string): string {
  if (!line.includes("\\")) return line;

  const blocked = blockedFragmentStarts(line);
  const stopAtPipe = /^\s*\|/.test(line);
  let out = "";
  let i = 0;

  while (i < line.length) {
    if (line[i] !== "\\") {
      out += line[i];
      i += 1;
      continue;
    }

    const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(i));
    if (!cmd || !isMathTriggerCommand(cmd[1])) {
      const width = cmd ? cmd[0].length : 2;
      out += line.slice(i, i + width);
      i += width;
      continue;
    }

    const start = scanFragmentStart(line, i);
    const end = scanFragmentEnd(line, i, stopAtPipe);
    const fragment = line.slice(start, end);

    if (
      end <= i ||
      blocked[start] ||
      fragment.includes("$") ||
      fragment.includes("`") ||
      fragment.includes(MASK_PREFIX) ||
      !commandsAreKnown(fragment) ||
      !bracesBalanced(fragment)
    ) {
      out += cmd[0];
      i += cmd[0].length;
      continue;
    }

    out = out.slice(0, out.length - (i - start)) + `$${fragment}$`;
    i = end;
  }

  return out;
}

/**
 * `\begin{aligned} ... \end{aligned}` written with no delimiters around it —
 * common from models that assume the host renders full LaTeX.
 */
function wrapBareEnvironments(text: string): string {
  return text.replace(/\\begin\{([a-zA-Z*]+)\}[\s\S]*?\\end\{\1\}/g, (match) =>
    commandsAreKnown(match) ? `\n$$\n${match.trim()}\n$$\n` : match,
  );
}

function wrapBareLatex(text: string): string {
  // Promoting an environment creates a `$$` block of its own; mask it before
  // the per-line pass or `\begin{aligned}` gets wrapped a second time, as
  // `$\begin{aligned}$`, and KaTeX is handed an environment with no body.
  const promoted = maskSpans(wrapBareEnvironments(text), MATH_SPAN_RE, "ENV");
  return promoted.restore(
    promoted.masked.split("\n").map(wrapBareLatexInLine).join("\n"),
  );
}

// ---------------------------------------------------------------------------
// display fences that were never closed
// ---------------------------------------------------------------------------

// A display block opens on a line that starts with `$$`; micromark's math flow
// then runs to the closing fence line (a line of dollars alone) or, when there
// is none, to the end of the document.
const DISPLAY_FENCE_OPEN_RE = /^ {0,3}\$\$(?!\s*$)(?!.*\$\$)/;
// An opener this pass already escaped; normalisation must stay idempotent.
const ESCAPED_DISPLAY_FENCE_OPEN_RE = /^ {0,3}\\\$\\\$(?!\s*$)(?!.*\$\$)/;
const DISPLAY_FENCE_BARE_RE = /^ {0,3}\$\$\s*$/;
const DISPLAY_FENCE_CLOSE_RE = /^ {0,3}\${2,}\s*$/;

/**
 * Keep an abandoned `$$` from eating the rest of the answer.
 *
 * A reply cut at the model's output limit can end inside a display formula;
 * the continuation then starts a new paragraph with no closing fence, and
 * micromark runs one math block over every remaining line. KaTeX gets the
 * whole tail as TeX, fails, and the lesson below the cut renders as a wall of
 * red error text instead of prose. The fence has no partner, so escape it and
 * let the line — formula source and all — render literally; the prose after
 * it parses normally again.
 *
 * A matching fence may follow an opening line that already contains TeX.
 * A new display expression starts a separate block and cannot close this one.
 *
 * The neutralised line is masked for the rest of the prose pass: the bare
 * commands left on it (`\max`, `\Big\`) would otherwise be picked up by the
 * bare-LaTeX wrapper and turned back into a formula, which fails again.
 */
function maskUnclosedDisplayFences(text: string): Mask {
  if (!text.includes("$$")) return { masked: text, restore: (value) => value };
  const spans: string[] = [];
  const lines = text.split("\n");
  let changed = false;

  for (let i = 0; i < lines.length; i += 1) {
    let abandoned = false;
    let escape = false;
    if (ESCAPED_DISPLAY_FENCE_OPEN_RE.test(lines[i])) {
      abandoned = true;
    } else if (DISPLAY_FENCE_OPEN_RE.test(lines[i]) || DISPLAY_FENCE_BARE_RE.test(lines[i])) {
      let close = -1;
      for (let j = i + 1; j < lines.length; j += 1) {
        if (DISPLAY_FENCE_CLOSE_RE.test(lines[j])) {
          close = j;
          break;
        }
        if (/^ {0,3}\$\$/.test(lines[j])) break;
      }
      if (close !== -1) {
        i = close;
        continue;
      }
      abandoned = true;
      escape = true;
    }
    if (!abandoned) continue;
    changed = true;
    spans.push(escape ? lines[i].replace("$$", "\\$\\$") : lines[i]);
    lines[i] = `${MASK_PREFIX}ABANDONED_FENCE${spans.length - 1}${MASK_SUFFIX}`;
  }

  if (!changed) return { masked: text, restore: (value) => value };
  const placeholder = new RegExp(
    `${MASK_PREFIX}ABANDONED_FENCE(\\d+)${MASK_SUFFIX}`,
    "g",
  );
  return {
    masked: lines.join("\n"),
    restore: (value) =>
      value.replace(placeholder, (_m, idx: string) => spans[Number(idx)] ?? ""),
  };
}

// ---------------------------------------------------------------------------
// stray dollars
// ---------------------------------------------------------------------------

/**
 * Escape every `$` that is not delimiting a formula.
 *
 * remark-math pairs dollar signs greedily across a line, so "$5 and $10"
 * renders as the formula "5 and " with both dollars consumed. Left alone that
 * is silent data loss, and it only bites the messages that happen to take the
 * rich renderer — which is why it reads as random.
 */
function escapeStrayDollars(text: string): string {
  let out = "";
  let i = 0;

  while (i < text.length) {
    const ch = text[i];

    if (ch === "\\") {
      out += text.slice(i, i + 2);
      i += 2;
      continue;
    }

    if (ch !== "$") {
      out += ch;
      i += 1;
      continue;
    }

    if (text.startsWith("$$", i)) {
      const close = text.indexOf("$$", i + 2);
      if (close === -1) {
        // Still streaming, or genuinely unbalanced: leave it as written.
        out += text.slice(i);
        break;
      }
      out += text.slice(i, close + 2);
      i = close + 2;
      continue;
    }

    const lineEnd = text.indexOf("\n", i + 1);
    const limit = lineEnd === -1 ? text.length : lineEnd;
    const close = text.indexOf("$", i + 1);

    if (close === -1 || close > limit) {
      // No partner on this line. A lone `$` is currency more often than an
      // unfinished formula, but escaping one mid-stream would flash a
      // backslash at the reader, so leave it: remark-math needs the pair too.
      out += "$";
      i += 1;
      continue;
    }

    const body = text.slice(i + 1, close);

    if (!looksLikeInlineMathBody(body)) {
      out += "\\$";
      i += 1;
      continue;
    }

    out += `$${tightenInlineMathBody(body)}$`;
    i = close + 1;
  }

  return out;
}

// ---------------------------------------------------------------------------
// entry points
// ---------------------------------------------------------------------------

/**
 * Is this slash-containing token a file path or URL rather than division?
 *
 * `\S*[\/\\]\S*` treats the whole of `1/(1+θ)` as a path and protects the
 * maths around it. Require a shape only a path has: a drive or `./`/`../`/
 * root prefix, a scheme, two separators, or a separator followed by a file
 * extension.
 */
function looksLikePathToken(value: string): boolean {
  return (
    /^(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|\/)/.test(value) ||
    /:\/\//.test(value) ||
    (value.match(/[\\/]/g)?.length ?? 0) >= 2 ||
    /^[\w.-]+[\\/][\w.-]+$/.test(value) ||
    /[\\/][^\\/]*\.[A-Za-z0-9]{1,8}(?:[?#].*)?$/.test(value)
  );
}

/**
 * Recover only single-letter scripted symbols; never rewrite Markdown code,
 * links, URLs or paths. Longer identifiers and unfinished scripts stay literal.
 * Routing uses this same transform so a recovered symbol always reaches KaTeX.
 */
export function wrapBareScriptMath(content: string): string {
  if (!/\b[A-Za-z]'?[_^]/.test(content)) return content;
  const scriptedSymbol =
    /(?<![\p{L}\p{N}_\\/.@'"{}^:])[A-Za-z]'?(?:[_^](?:\{(?:\d+(?:\.\d+)?|[A-Za-z])\}|\d+|[A-Za-z])){1,2}(?![\p{L}\p{N}_{}^'"@:\-]|\.[\p{L}\p{N}])/gu;
  const prose: [number, number][] = [];
  const visit = (node: Nodes): void => {
    // Text inside links is intentionally left alone too. Positions refer to
    // the original source, so the output preserves the original Markdown.
    if (["link", "linkReference", "image", "imageReference"].includes(node.type)) {
      return;
    }
    if (node.type === "text") {
      const start = node.position?.start.offset;
      const end = node.position?.end.offset;
      if (start !== undefined && end !== undefined) prose.push([start, end]);
    } else if ("children" in node) {
      node.children.forEach(visit);
    }
  };
  // Markdown can pair the underscores in `R'_L … B_{0.707}` as emphasis.
  // Mask candidate subscripts with a single code unit for parsing only, so
  // the resulting positions still refer to the original text.
  const parseSource = content.replace(scriptedSymbol, (symbol) => symbol.replaceAll("_", "\uE000"));
  visit(fromMarkdown(parseSource));
  const protectedRanges: [number, number][] = [];
  for (const pattern of [
    MATH_SPAN_RE,
    /<code\b[^>]*>[\s\S]*?<\/code>|<pre\b[^>]*>[\s\S]*?<\/pre>|\b(?:[a-z][a-z0-9+.-]*:\/\/|www\.)\S+/gi,
  ]) {
    for (const match of content.matchAll(pattern)) {
      protectedRanges.push([match.index, match.index + match[0].length]);
    }
  }
  for (const match of content.matchAll(/\S*[\/\\]\S*/g)) {
    if (looksLikePathToken(match[0])) {
      protectedRanges.push([match.index, match.index + match[0].length]);
    }
  }
  protectedRanges.sort((a, b) => a[0] - b[0]);
  // Only unpaired dollars in prose can start unfinished streaming math.
  // Code/links and complete math must not suppress later bare symbols.
  let proseIndex = 0;
  let protectedIndex = 0;
  const unfinished: [number, number][] = [];
  for (const match of content.matchAll(/(?<!\\)\$/g)) {
    const offset = match.index;
    while (proseIndex < prose.length && prose[proseIndex][1] <= offset) proseIndex++;
    while (
      protectedIndex < protectedRanges.length && protectedRanges[protectedIndex][1] <= offset
    ) protectedIndex++;
    if (
      !prose[proseIndex] || prose[proseIndex][0] > offset ||
      (protectedRanges[protectedIndex] && protectedRanges[protectedIndex][0] <= offset)
    ) continue;
    const newline = content.indexOf("\n", offset);
    unfinished.push([offset, newline === -1 ? content.length : newline]);
  }
  protectedRanges.push(...unfinished);
  protectedRanges.sort((a, b) => a[0] - b[0]);
  proseIndex = 0;
  protectedIndex = 0;
  return content.replace(
    scriptedSymbol,
    (symbol, offset: number) => {
      const end = offset + symbol.length;
      while (proseIndex < prose.length && prose[proseIndex][1] <= offset) proseIndex++;
      while (
        protectedIndex < protectedRanges.length && protectedRanges[protectedIndex][1] <= offset
      ) protectedIndex++;
      const range = prose[proseIndex];
      const protectedRange = protectedRanges[protectedIndex];
      if (
        !range || offset < range[0] || end > range[1] ||
        (protectedRange && protectedRange[0] < end)
      ) return symbol;
      // `1-F_L(u)`: an uppercase symbol with a letter script, after a minus or
      // before an argument list, is maths. A lowercase symbol is usually an
      // identifier (`f_0()`), and an uppercase one with a numeric script is
      // usually an identifier too (`E_1()`), so both keep their written shape.
      const name = symbol.replace(/[{}]/g, "");
      if (
        (content[end] === "(" || content[offset - 1] === "-") &&
        !(/^[A-Z]/.test(symbol) && /[_^][A-Za-z]/.test(name))
      ) {
        return symbol;
      }
      // Duplicate subscripts/superscripts are not valid LaTeX.
      if (
        (symbol.match(/_/g)?.length ?? 0) > 1 ||
        (symbol.match(/\^/g)?.length ?? 0) > 1
      ) return symbol;
      return `$${symbol}$`;
    },
  );
}

function normalizeProse(text: string, mathContext: boolean): string {
  // Unwrap first: this is the one step that reads code spans rather than
  // hiding them.
  let result = text.replace(
    INLINE_CODE_SPAN_RE,
    (match, _ticks: string, inner: string) =>
      backtickedLatex(inner, mathContext) ?? match,
  );

  const code = maskSpans(result, INLINE_CODE_SPAN_RE, "CODE");
  result = code.masked;

  const abandoned = maskUnclosedDisplayFences(result);
  result = abandoned.masked;
  result = normalizeDoubledDelimiters(result);
  // editor.md examples wrap `\( ... \)` inside `$$ ... $$`; strip the inner
  // pair rather than nesting delimiters.
  result = result.replace(
    /\$\$\s*\\\(([\s\S]*?)\\\)\s*\$\$/g,
    (_match, expr: string) => `\n$$\n${expr.trim()}\n$$\n`,
  );
  result = convertBracketDelimiters(result);
  result = convertParenDelimiters(result);

  // Pair the dollars first as well: a loose formula (`$\lim a_n = $ ____`) is
  // no MATH_SPAN_RE match until it is tightened, and the bare-LaTeX pass would
  // otherwise wrap its body a second time (`$$\lim a_n =$ $`).
  result = escapeStrayDollars(result);
  const math = maskSpans(result, MATH_SPAN_RE, "MATH");
  result = math.restore(wrapBareLatex(math.masked));
  result = escapeStrayDollars(result);

  return code.restore(abandoned.restore(result));
}

/**
 * A tool argument decoded as JSON turns `\begin` into U+0008 followed by
 * `egin` (`\b` is a JSON escape), `\frac` into U+000C + `rac`, and `\right`
 * into U+000D + `ight`. Those control characters are never prose, so spell
 * the escape out again before the maths is parsed; otherwise a matrix stored
 * while the writer side was broken stays unrenderable for good.
 *
 * Tab and newline are left alone: they are ordinary whitespace far more often
 * than they are `\theta` or `\nabla`.
 */
const DECODED_LATEX_ESCAPE_RE = /([\u0008\u000C\u000D])([A-Za-z]+)/g;
const DECODED_LATEX_ESCAPE: Record<string, string> = {
  "\u0008": "b",
  "\u000C": "f",
  "\u000D": "r",
};

/**
 * Only spell the escape out when it restores a command KaTeX knows: a form
 * feed between extracted PDF pages ("\fChapter") is not a mangled `\frac`.
 */
function restoreDecodedEscape(match: string, character: string, letters: string): string {
  const name = DECODED_LATEX_ESCAPE[character] + letters;
  return KATEX_COMMANDS.has(name) ? `\\${name}` : match;
}

/**
 * Rewrite a model's maths into delimiters remark-math reads correctly.
 * Idempotent: running it on its own output is a no-op.
 */
export function normalizeMathMarkup(content: string): string {
  if (!content) return content;
  const value = String(content).replace(DECODED_LATEX_ESCAPE_RE, restoreDecodedEscape);
  // Decided once for the whole document, not per paragraph: the evidence that
  // a page is about maths is usually in a different paragraph from the
  // undecorated expression that needs the benefit of the doubt.
  const mathContext =
    /\$\$/.test(value) ||
    hasInlineMathCandidate(value) ||
    hasBareLatexTrigger(value);
  return wrapBareScriptMath(
    mapMarkdownProse(value, (text) => normalizeProse(text, mathContext)),
  );
}

/**
 * Does a `$...$` pair in this text read as a formula? Mirrors the decision
 * `escapeStrayDollars` makes, so renderer routing and rendering agree.
 */
export function hasInlineMathCandidate(content: string): boolean {
  if (!content.includes("$")) return false;
  const withoutEscaped = content.replace(/\\\$/g, "");
  for (const match of withoutEscaped.matchAll(/\$([^$\n]{1,400})\$/g)) {
    if (looksLikeInlineMathBody(match[1])) return true;
  }
  return false;
}

/**
 * Does this text contain bare LaTeX `normalizeMathMarkup` would wrap? Used to
 * route between the cheap renderer and the KaTeX one, so it has to agree with
 * the normaliser: under-reporting means the formula never reaches KaTeX, while
 * over-reporting only costs a plugin load.
 */
export function hasBareLatexTrigger(content: string): boolean {
  if (!content.includes("\\")) return false;
  for (const match of content.matchAll(/\\([a-zA-Z]+)/g)) {
    if (isMathTriggerCommand(match[1])) return true;
  }
  return false;
}
