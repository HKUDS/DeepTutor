/**
 * Auto-grow a controlled textarea so it fits its content from a single
 * line up to a fixed maximum, after which it scrolls. Sharing one hook
 * across composers keeps their sizing behavior identical — divergent
 * imperative implementations have previously caused subtle keystroke
 * bugs (e.g. height not shrinking after Backspace on a Shift+Enter
 * line).
 *
 * Measure an out-of-flow textarea instead of resetting the live field.
 * Even a temporary shrink can clamp a sibling chat's scrollTop; restoring
 * the field's height does not restore that position, so the next streamed
 * update pulls the messages back down and makes them jitter while typing.
 */

import { useCallback, useLayoutEffect, useRef, type RefObject } from "react";

const MEASUREMENT_STYLES = [
  "box-sizing", "width", "font-family", "font-size", "font-weight",
  "font-style", "font-stretch", "font-variant", "font-feature-settings",
  "font-variation-settings", "line-height", "letter-spacing", "word-spacing",
  "text-indent", "text-transform", "text-align", "direction", "tab-size",
  "white-space", "word-break", "overflow-wrap",
  "padding-top", "padding-right", "padding-bottom", "padding-left",
  "border-top-width", "border-right-width", "border-bottom-width",
  "border-left-width", "border-style",
] as const;

function copyMeasurementStyles(el: HTMLTextAreaElement, mirror: HTMLTextAreaElement) {
  const computed = el.ownerDocument.defaultView!.getComputedStyle(el);
  for (const property of MEASUREMENT_STYLES) {
    const value = computed.getPropertyValue(property);
    if (mirror.style.getPropertyValue(property) !== value) {
      mirror.style.setProperty(property, value);
    }
  }
}

/** Inline font and padding only. The hook writes height itself, and that must not bust the cache. */
function sizingDeclaration(el: HTMLElement): string {
  const style = el.style;
  return [
    style.fontFamily, style.fontSize, style.fontWeight, style.fontStyle,
    style.lineHeight, style.letterSpacing,
    style.paddingTop, style.paddingRight, style.paddingBottom, style.paddingLeft,
    style.borderTopWidth, style.borderRightWidth, style.borderBottomWidth, style.borderLeftWidth,
    style.boxSizing,
  ].join(" ");
}

function measurementIdentity(el: HTMLTextAreaElement): string {
  const root = el.ownerDocument.documentElement;
  const parts = [
    root.getAttribute("data-theme") ?? "",
    root.className,
    root.getAttribute("style") ?? "",
    sizingDeclaration(root),
    el.className,
    sizingDeclaration(el),
  ];
  let node = el.parentElement;
  while (node && node !== root) {
    parts.push(node.className, sizingDeclaration(node));
    node = node.parentElement;
  }
  return parts.join("\n");
}

function measureContentHeight(
  el: HTMLTextAreaElement,
  mirrorRef: { current: HTMLTextAreaElement | null },
  styledWidth: { current: number | null },
  styledKey: { current: string | null },
  width: number | null,
): number {
  const doc = el.ownerDocument;
  let mirror = mirrorRef.current;
  if (!mirror || mirror.ownerDocument !== doc || !mirror.isConnected) {
    mirror?.remove();
    mirror = doc.createElement("textarea");
    mirror.tabIndex = -1;
    mirror.setAttribute("aria-hidden", "true");
    Object.assign(mirror.style, {
      position: "fixed", left: "-10000px", top: "0", visibility: "hidden",
      height: "auto", minHeight: "0", maxHeight: "none",
      minWidth: "0", maxWidth: "none", overflow: "hidden",
      transition: "none", pointerEvents: "none",
    });
    mirrorRef.current = mirror;
    styledWidth.current = null;
    styledKey.current = null;
  }
  mirror.rows = el.rows;
  mirror.wrap = el.wrap;
  mirror.value = el.value;
  // No placeholder: wrapped hint text must not grow an empty composer.
  // Copy computed styles because a body-level mirror has different ancestors.
  // getComputedStyle on the live field flushes layout for the whole column,
  // including a long transcript (#2743 / #3008). Once ResizeObserver has a
  // width, reuse the copied styles until that width, the theme, or a font or
  // padding class/inline style along the field changes. Height is omitted:
  // this hook writes it.
  const identity = measurementIdentity(el);
  const warm = width != null && width > 0
    && styledWidth.current === width
    && styledKey.current === identity;
  if (!warm) {
    copyMeasurementStyles(el, mirror);
    if (width != null && width > 0) {
      styledWidth.current = width;
      styledKey.current = identity;
    }
  }
  // Reuse one out-of-flow mirror: adding/removing a body child on each key
  // invalidates styles across long tutoring transcripts.
  if (!mirror.isConnected) doc.body.appendChild(mirror);
  return mirror.scrollHeight;
}

export interface AutoSizedTextareaOptions {
  /** Minimum height in pixels (clamps ``scrollHeight`` from below). */
  min?: number;
  /** Maximum height in pixels; beyond this the textarea scrolls. */
  max?: number;
}

export function useAutoSizedTextarea(
  ref: RefObject<HTMLTextAreaElement | null>,
  value: string,
  { min = 0, max = Number.POSITIVE_INFINITY }: AutoSizedTextareaOptions = {},
): void {
  const mirrorRef = useRef<HTMLTextAreaElement | null>(null);
  const styledWidth = useRef<number | null>(null);
  const styledKey = useRef<string | null>(null);
  const widthRef = useRef<number | null>(null);
  const resize = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const natural = measureContentHeight(
      el, mirrorRef, styledWidth, styledKey, widthRef.current,
    );
    const bounded = Math.min(Math.max(natural, min), max);
    el.style.height = `${bounded}px`;
    el.style.overflowY = natural > max ? "auto" : "hidden";
  }, [ref, min, max]);

  useLayoutEffect(resize, [resize, value]);

  useLayoutEffect(() => () => {
    mirrorRef.current?.remove();
    mirrorRef.current = null;
  }, []);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let previousWidth: number | undefined;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const width = entry.contentRect.width;
      // Ignore height notifications caused by our own measurement, but keep
      // track of hidden panels so reopening at the same width remeasures.
      if (width === previousWidth) return;
      previousWidth = width;
      widthRef.current = width;
      if (width > 0) resize();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref, resize]);
}
