/**
 * Arithmetic the learner has already set up, worked out on the spot.
 *
 * A calculation is only ever answered when it can be read one way. Thousands
 * and decimal separators swap roles between languages, and a wrong number that
 * looks right is worse than none, so anything ambiguous returns ``null``.
 * There is no ``eval`` and no model call: a small parser over + - * / ^ % ( ).
 */

export interface CalcResult {
  /** The calculation as it was read, without labels or units. */
  expression: string;
  value: number;
  /** Ready to insert, in a notation that cannot be misread next to it. */
  text: string;
  /** The text is shorter than the exact value. */
  rounded: boolean;
}

type Decimal = "," | ".";

const NUMBER = /\d[\d.,]*/g;
const ALLOWED_TAIL = /[\d\s.,+\-*/:()%^]+$/;
const MAX_LENGTH = 2000;

function normalizeSymbols(text: string): string {
  return text
    .replace(/\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, "(($1)/($2))")
    .replace(/\\(?:cdot|times)(?![a-zA-Z])/g, "*")
    .replace(/\\div(?![a-zA-Z])/g, "/")
    .replace(/\\(?:left|right)(?![a-zA-Z])/g, "")
    .replace(/\\[,;:! ]/g, "")
    .replace(/\\%/g, "%")
    .replace(/\{([.,])\}/g, "$1")
    .replace(/[$€\u200b]/g, "")
    .replace(/[×·∙⋅✕]/g, "*")
    .replace(/÷/g, "/")
    .replace(/[−–]/g, "-")
    .replace(/[\u00a0\u202f\u2009]/g, " ")
    .replace(/(\d)\s*[xX]\s*(?=[\d(])/g, "$1*");
}

/** What a single number proves about the decimal separator, if anything. */
function decimalEvidence(raw: string): Decimal | null | "invalid" {
  const separators = raw.replace(/\d/g, "");
  if (!separators) return null;
  const other = (sep: string): Decimal => (sep === "," ? "." : ",");
  const last = separators[separators.length - 1] as Decimal;
  if (new Set(separators).size === 2) {
    const [whole, fraction] = [
      raw.slice(0, raw.lastIndexOf(last)),
      raw.slice(raw.lastIndexOf(last) + 1),
    ];
    const group = other(last);
    const grouped = new RegExp(`^\\d{1,3}(\\${group}\\d{3})+$`).test(whole);
    return grouped && fraction ? last : "invalid";
  }
  if (separators.length > 1) {
    return new RegExp(`^\\d{1,3}(\\${last}\\d{3})+$`).test(raw)
      ? other(last)
      : "invalid";
  }
  const [whole, fraction] = raw.split(last);
  if (!fraction) return "invalid";
  if (fraction.length !== 3 || whole.length > 3 || /^0/.test(whole)) return last;
  // 22.000 and 22,000 are twenty-two thousand in either notation.
  return fraction === "000" ? other(last) : null;
}

function resolveDecimal(expression: string, preferred: Decimal): Decimal | null {
  const seen = new Set<Decimal>();
  let undecided = false;
  for (const raw of expression.match(NUMBER) ?? []) {
    const evidence = decimalEvidence(raw);
    if (evidence === "invalid") return null;
    if (evidence) seen.add(evidence);
    else if (/[.,]/.test(raw)) undecided = true;
  }
  if (seen.size === 2) return undecided ? null : preferred;
  const [only] = seen;
  if (only && only !== preferred && undecided) return null;
  return only ?? preferred;
}

function readNumber(raw: string, decimal: Decimal): number {
  const own = decimalEvidence(raw);
  const point = own === "," || own === "." ? own : decimal;
  const group = point === "," ? "." : ",";
  return Number(raw.split(group).join("").replace(point, "."));
}

/** Recursive descent; throws on anything that is not a complete calculation. */
function evaluate(expression: string, decimal: Decimal): number {
  const tokens = expression.match(/\d[\d.,]*|[+\-*/:()%^]|\S/g) ?? [];
  let at = 0;
  const fail = (): never => {
    throw new Error("not a calculation");
  };
  const sum = (): number => {
    let value = product();
    while (tokens[at] === "+" || tokens[at] === "-") {
      value = tokens[at++] === "+" ? value + product() : value - product();
    }
    return value;
  };
  const product = (): number => {
    let value = signed();
    while (tokens[at] === "*" || tokens[at] === "/" || tokens[at] === ":") {
      value = tokens[at++] === "*" ? value * signed() : value / signed();
    }
    return value;
  };
  const signed = (): number => {
    if (tokens[at] === "-") {
      at += 1;
      return -signed();
    }
    if (tokens[at] === "+") {
      at += 1;
      return signed();
    }
    return power();
  };
  const power = (): number => {
    const base = atom();
    if (tokens[at] !== "^") return base;
    at += 1;
    return base ** signed();
  };
  const atom = (): number => {
    const token = tokens[at++];
    let value: number;
    if (token === "(") {
      value = sum();
      if (tokens[at++] !== ")") fail();
    } else if (token && /^\d/.test(token)) {
      value = readNumber(token, decimal);
    } else {
      return fail();
    }
    while (tokens[at] === "%") {
      at += 1;
      value /= 100;
    }
    return value;
  };
  const value = sum();
  if (at !== tokens.length || !Number.isFinite(value)) fail();
  return value;
}

function format(value: number, decimal: Decimal): { text: string; rounded: boolean } {
  const exact = Number(value.toPrecision(12));
  const shown =
    Math.abs(exact) >= 1 ? Number(exact.toFixed(4)) : Number(exact.toPrecision(6));
  const english = new Intl.NumberFormat("en-US", { maximumFractionDigits: 12 }).format(
    shown === 0 ? 0 : shown,
  );
  return {
    text:
      decimal === "."
        ? english
        : english.replace(/[.,]/g, (sep) => (sep === "," ? "." : ",")),
    rounded: shown !== exact,
  };
}

/** Drop what introduces a calculation: "a)", "2:", "- ", "1. ". */
function stripLabel(text: string, afterWord: boolean): string {
  let rest = text.trim();
  if (afterWord) {
    // "Gewinn:", "Produkt 1:", "a)"
    rest = rest.replace(/^(?:\d{0,3}\s*[:)])\s*/, "");
  } else {
    rest = rest
      .replace(/^[-*]\s+(?=[\d(])/, "")
      .replace(/^\d{1,2}\)\s*/, "")
      .replace(/^\d{1,2}\.\s+/, "");
    // ":" also divides. A lone digit in front of a whole calculation numbers
    // the line ("2:22.000*1+…"); "100:4" and "8:4" stay divisions.
    const label = /^(?:\d:|\d{1,3}:\s+)(.+)$/.exec(rest);
    if (label && /[\d)]\s*[+\-*/:^]/.test(label[1])) rest = label[1];
  }
  return rest.trim();
}

function calculate(source: string, afterWord: boolean, language: string): CalcResult | null {
  const expression = stripLabel(source, afterWord);
  if (!expression || expression.length > MAX_LENGTH) return null;
  if (afterWord && /^[+\-*/:^%]/.test(expression)) return null;
  // A bare number is not a calculation.
  if (!/[\d)%]\s*[+\-*/:^]\s*[\d(+-]/.test(expression)) return null;
  const preferred: Decimal = /^(en|ja|ko|zh)/.test(language) ? "." : ",";
  const decimal = resolveDecimal(expression, preferred);
  if (!decimal) return null;
  try {
    const value = evaluate(expression, decimal);
    // Follow the other notation only when it was written out with thousands:
    // "2.5*1000" on a German screen must not come back as "2,500".
    const foreign = decimal !== preferred && expression.includes(preferred);
    const notation = foreign ? decimal : preferred;
    return { expression, value, ...format(value, notation) };
  } catch {
    return null;
  }
}

/** The calculation that ends in the "=" right before the caret. */
export function calculateBeforeCaret(textBeforeCaret: string, language: string): CalcResult | null {
  const line = textBeforeCaret.slice(textBeforeCaret.lastIndexOf("\n") + 1);
  const ending = /^(.*)=\s*$/.exec(line);
  if (!ending || line.length > MAX_LENGTH) return null;
  const segment = normalizeSymbols(ending[1].slice(ending[1].lastIndexOf("=") + 1));
  const tail = ALLOWED_TAIL.exec(segment);
  if (!tail) return null;
  const before = segment.slice(0, tail.index);
  // "x2*3" or "f(2+3)": the calculation belongs to something unreadable.
  if (before && !/^[\s:)]/.test(tail[0])) return null;
  return calculate(tail[0], Boolean(before), language);
}

/** A passage the learner selected; all of it has to be one calculation. */
export function calculateSelection(selected: string, language: string): CalcResult | null {
  if (selected.length > MAX_LENGTH) return null;
  const text = normalizeSymbols(selected).trim();
  if (!text || text.includes("\n")) return null;
  const parts = text.split("=").map((part) => part.trim()).filter(Boolean);
  for (const part of parts.reverse()) {
    const tail = ALLOWED_TAIL.exec(part);
    if (!tail) continue;
    const before = part.slice(0, tail.index);
    if (before && !/^\s*\d{0,3}\s*[:)]/.test(tail[0])) continue;
    const result = calculate(tail[0], Boolean(before), language);
    if (result) return result;
  }
  return null;
}
