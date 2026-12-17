"use client";

import { useMemo, type CSSProperties } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";

import { looksLikeInlineMathBody } from "@/lib/latex-normalize";

type UserMathSegment =
  | { kind: "text"; value: string }
  | { kind: "math"; value: string; display: boolean };

const FENCED_CODE_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~)/g;
const INLINE_CODE_RE = /(`[^`\n]*`)/g;

/**
 * Split a learner's message into literal text and explicit math.
 *
 * Only `$...$` and `$$...$$` count: the learner opted in, so their delimiters
 * are the intent. Fenced code and inline code stay literal, and a pair that
 * does not read as a formula (prices, paths, `$PATH`) stays literal too.
 */
export function splitUserMath(content: string): UserMathSegment[] {
  const segments: UserMathSegment[] = [];
  for (const chunk of content.split(FENCED_CODE_RE)) {
    if (!chunk) continue;
    if (/^(```|~~~)/.test(chunk)) {
      appendText(segments, chunk);
      continue;
    }
    for (const part of chunk.split(INLINE_CODE_RE)) {
      if (!part) continue;
      if (/^`[^`\n]*`$/.test(part)) {
        appendText(segments, part);
        continue;
      }
      splitProse(part, segments);
    }
  }
  return segments;
}

function splitProse(text: string, segments: UserMathSegment[]): void {
  let cursor = 0;
  while (cursor < text.length) {
    const open = findDollar(text, cursor);
    if (open === -1) {
      appendText(segments, text.slice(cursor));
      return;
    }
    const display = text[open + 1] === "$";
    const bodyStart = open + (display ? 2 : 1);
    // remark-math only pairs inline dollars within one line; a crossing pair
    // is usually two prices on separate lines.
    const lineEnd = display ? undefined : text.indexOf("\n", bodyStart);
    const close = display
      ? findDoubleDollar(text, bodyStart)
      : findDollar(text, bodyStart, lineEnd);
    if (close === -1) {
      if (!display) {
        // A lone inline dollar: keep it literal and keep scanning after it.
        appendText(segments, text.slice(cursor, bodyStart));
        cursor = bodyStart;
        continue;
      }
      appendText(segments, text.slice(cursor));
      return;
    }
    const body = text.slice(bodyStart, close);
    // Display math is explicit; inline math has to read as a formula rather
    // than currency or prose (the shared assistant-message heuristics).
    const isMath = display
      ? body.trim().length > 0
      : looksLikeInlineMathBody(body);
    if (isMath) {
      appendText(segments, text.slice(cursor, open));
      segments.push({ kind: "math", value: body, display });
      cursor = close + (display ? 2 : 1);
    } else {
      // Keep the opening delimiter literal and keep looking after it.
      appendText(segments, text.slice(cursor, bodyStart));
      cursor = bodyStart;
    }
  }
}

function findDollar(text: string, from: number, before?: number): number {
  const limit = before === undefined || before === -1 ? text.length : before;
  let index = text.indexOf("$", from);
  while (index !== -1 && index <= limit) {
    if (!isEscaped(text, index)) return index;
    index = text.indexOf("$", index + 1);
  }
  return -1;
}

function findDoubleDollar(text: string, from: number): number {
  let index = text.indexOf("$$", from);
  while (index !== -1) {
    if (!isEscaped(text, index)) return index;
    index = text.indexOf("$$", index + 2);
  }
  return -1;
}

function isEscaped(text: string, index: number): boolean {
  return text[index - 1] === "\\";
}

function appendText(segments: UserMathSegment[], value: string): void {
  if (!value) return;
  const previous = segments[segments.length - 1];
  if (previous?.kind === "text") {
    previous.value += value;
    return;
  }
  segments.push({ kind: "text", value });
}

function MathSegment({
  segment,
}: {
  segment: Extract<UserMathSegment, { kind: "math" }>;
}) {
  const html = useMemo(() => {
    try {
      return katex.renderToString(segment.value, {
        displayMode: segment.display,
        throwOnError: true,
        trust: false,
        strict: "ignore",
        maxExpand: 1000,
        maxSize: 20,
        output: "htmlAndMathml",
      });
    } catch {
      return null;
    }
  }, [segment.value, segment.display]);

  if (!html) {
    return (
      <span className="whitespace-pre-wrap">
        {segment.display ? `$$${segment.value}$$` : `$${segment.value}$`}
      </span>
    );
  }

  return segment.display ? (
    <div
      dir="ltr"
      className="my-2 overflow-x-auto whitespace-normal"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  ) : (
    <span
      dir="ltr"
      className="mx-0.5 inline-block whitespace-normal align-middle"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

/** A user message with only its explicit formulas rendered. */
export default function UserMathText({
  content,
  size = 14,
}: {
  content: string;
  size?: number;
}) {
  const source = typeof content === "string" ? content : "";
  const segments = useMemo(() => splitUserMath(source), [source]);

  return (
    <div
      className="learning-text"
      style={{ "--learning-text-base": `${size}px` } as CSSProperties}
    >
      {segments.map((segment, index) =>
        segment.kind === "text" ? (
          <span key={index} className="whitespace-pre-wrap">
            {segment.value}
          </span>
        ) : (
          <MathSegment key={index} segment={segment} />
        ),
      )}
    </div>
  );
}
