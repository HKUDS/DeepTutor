"use client";

import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import {
  calculateBeforeCaret,
  calculateSelection,
  type CalcResult,
} from "@/lib/inline-calc";

interface Offer {
  field: HTMLTextAreaElement;
  /** Field content the offer was made for; a stale offer is never inserted. */
  value: string;
  /** Range the result replaces (empty for a plain insertion). */
  from: number;
  to: number;
  insert: string;
  result: CalcResult;
  left: number;
  top: number;
}

const ACCEPT_KEY = "Tab";

const MIRRORED = [
  "boxSizing", "paddingTop", "paddingRight", "paddingBottom", "paddingLeft",
  "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth",
  "fontFamily", "fontSize", "fontWeight", "fontStyle", "letterSpacing",
  "lineHeight", "textIndent", "textTransform", "tabSize",
] as const;

/** Viewport position just below a character of a textarea. */
function pointBelow(field: HTMLTextAreaElement, index: number) {
  const style = window.getComputedStyle(field);
  const mirror = document.createElement("div");
  for (const name of MIRRORED) mirror.style[name] = style[name];
  Object.assign(mirror.style, {
    position: "fixed", visibility: "hidden", left: "0", top: "0",
    borderStyle: "solid", whiteSpace: "pre-wrap", overflowWrap: "break-word",
    width: `${field.offsetWidth}px`,
  });
  mirror.textContent = field.value.slice(0, index);
  const marker = document.createElement("span");
  marker.textContent = "\u200b";
  mirror.appendChild(marker);
  document.body.appendChild(mirror);
  const box = field.getBoundingClientRect();
  const left = box.left + marker.offsetLeft - field.scrollLeft;
  const top = box.top + marker.offsetTop + marker.offsetHeight - field.scrollTop;
  mirror.remove();
  const view = window.visualViewport;
  const width = view?.width ?? window.innerWidth;
  const height = view?.height ?? window.innerHeight;
  return {
    left: Math.max(8, Math.min(left, width - 180)),
    top: Math.max(8, Math.min(top, box.bottom, height - 44) + 4),
  };
}

function offerFor(field: HTMLTextAreaElement, language: string): Offer | null {
  if (field.disabled || field.readOnly) return null;
  const { value, selectionStart: start, selectionEnd: end } = field;
  if (start === end) {
    // Only at the end of a line: there is nothing to work out in front of a
    // result that is already written.
    if (!/^[ \t]*(\n|$)/.test(value.slice(end))) return null;
    const result = calculateBeforeCaret(value.slice(0, start), language);
    if (!result) return null;
    const insert = (value[start - 1] === "=" ? " " : "") + result.text;
    return { field, value, from: start, to: start, insert, result, ...pointBelow(field, start) };
  }
  const result = calculateSelection(value.slice(start, end), language);
  if (!result) return null;
  const selected = value.slice(start, end).trimEnd();
  // The selection already carries its result.
  if (selected.includes("=") && !selected.endsWith("=")) return null;
  const from = start + selected.length;
  // Replace a result already standing behind the calculation instead of
  // writing a second one next to it.
  const complete = selected.endsWith("=");
  const written = (complete
    ? /^[ \t]*(?:-?\d[\d.,]*)?/
    : /^[ \t]*=[ \t]*(?:-?\d[\d.,]*)?/
  ).exec(value.slice(from));
  const to = from + (written?.[0].length ?? 0);
  if (/^[ \t]*[+\-*/:^%\d(]/.test(value.slice(to))) return null;
  const insert = `${complete ? " " : " = "}${result.text}`;
  return { field, value, from, to, insert, result, ...pointBelow(field, from) };
}

/** Insert as typing would, so React sees it and Ctrl+Z takes it back. */
function insertInto({ field, from, to, insert }: Offer) {
  field.focus();
  field.setSelectionRange(from, to);
  if (document.execCommand?.("insertText", false, insert)) return;
  const next = field.value.slice(0, from) + insert + field.value.slice(to);
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(field, next);
  field.setSelectionRange(from + insert.length, from + insert.length);
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

/**
 * Works out a calculation the learner has written, in any text field.
 *
 * Type "10004*0,8=" or select a calculation, and its result is offered next to
 * it; a click or Tab writes it in. The learner still sets the calculation up —
 * this only replaces the pocket calculator.
 */
export function InlineCalculator() {
  const { t, i18n } = useTranslation();
  const language = i18n?.language ?? "en";
  const [offer, setOffer] = useState<Offer | null>(null);

  useEffect(() => {
    let frame = 0;
    const update = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => {
        const field = document.activeElement;
        setOffer(field instanceof HTMLTextAreaElement ? offerFor(field, language) : null);
      });
    };
    const events = ["input", "keyup", "pointerup", "selectionchange", "focusin", "focusout"];
    for (const name of events) document.addEventListener(name, update);
    document.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    window.visualViewport?.addEventListener("resize", update);
    return () => {
      window.cancelAnimationFrame(frame);
      for (const name of events) document.removeEventListener(name, update);
      document.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
      window.visualViewport?.removeEventListener("resize", update);
    };
  }, [language]);

  const accept = useCallback((current: Offer) => {
    setOffer(null);
    if (current.field.isConnected && current.field.value === current.value) insertInto(current);
  }, []);

  useEffect(() => {
    if (!offer) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing || event.target !== offer.field) return;
      if (event.key === "Tab" && !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey) {
        event.preventDefault();
        event.stopPropagation();
        accept(offer);
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [accept, offer]);

  if (!offer) return null;
  const { result } = offer;
  return createPortal(
    <button
      type="button"
      // Keep focus and selection in the text field.
      onPointerDown={(event) => event.preventDefault()}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => accept(offer)}
      aria-label={t("Insert result {{result}}", { result: result.text })}
      className="fixed z-[70] inline-flex min-h-8 items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[13px] font-medium tabular-nums text-[var(--foreground)] shadow-md transition-colors hover:bg-[var(--muted)] [@media(pointer:coarse)]:min-h-10"
      style={{ left: offer.left, top: offer.top }}
    >
      {result.rounded ? "≈" : "="} {result.text}
      <kbd className="font-sans text-[10.5px] font-normal text-[var(--muted-foreground)] [@media(pointer:coarse)]:hidden">{ACCEPT_KEY}</kbd>
    </button>,
    document.body,
  );
}
