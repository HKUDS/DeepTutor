import { browserStorage } from "@/shared/storage";

export interface LocalCalendarDate {
  readonly year: number;
  readonly month: number;
  readonly day: number;
}

export const ANNIVERSARY_WINDOW_START: LocalCalendarDate = Object.freeze({
  year: 2026,
  month: 12,
  day: 28,
});

export const ANNIVERSARY_WINDOW_END: LocalCalendarDate = Object.freeze({
  year: 2027,
  month: 1,
  day: 11,
});

export const ANNIVERSARY_DISMISSED_STORAGE_KEY =
  "deeptutor.anniversary.2026.dismissed";

export const ANNIVERSARY_FADE_OUT_MS = 240;

export type AnniversaryConfettiLayer = "far" | "near";
export type AnniversaryConfettiTone =
  | "brand"
  | "gold"
  | "peach"
  | "cream"
  | "stone";
export type AnniversaryConfettiShape = "strip" | "dot";

export interface AnniversaryConfettiPiece {
  readonly id: number;
  readonly layer: AnniversaryConfettiLayer;
  readonly shape: AnniversaryConfettiShape;
  readonly tone: AnniversaryConfettiTone;
  readonly leftPct: number;
  readonly widthPx: number;
  readonly heightPx: number;
  readonly dropSec: number;
  readonly delaySec: number;
  readonly swaySec: number;
  readonly flipSec: number;
  readonly flipDelaySec: number;
}

function toLocalDateCode(date: LocalCalendarDate): number {
  return date.year * 10000 + date.month * 100 + date.day;
}

export function isAnniversaryActive(now: Date = new Date()): boolean {
  if (Number.isNaN(now.getTime())) return false;
  const current = toLocalDateCode({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    day: now.getDate(),
  });
  return (
    current >= toLocalDateCode(ANNIVERSARY_WINDOW_START) &&
    current <= toLocalDateCode(ANNIVERSARY_WINDOW_END)
  );
}

// In-memory fallback used only when sessionStorage is unavailable (e.g. restricted
// iframe or quota failure), so dismissing still hides the effect for the session.
let sessionFallbackDismissed = false;
const listeners = new Set<() => void>();

function notifyListeners(): void {
  for (const listener of listeners) {
    listener();
  }
}

export function readAnniversaryDismissed(): boolean {
  if (sessionFallbackDismissed) return true;
  return browserStorage.readRaw("session", ANNIVERSARY_DISMISSED_STORAGE_KEY) === "1";
}

export function dismissAnniversary(): void {
  const persisted = browserStorage.writeRaw(
    "session",
    ANNIVERSARY_DISMISSED_STORAGE_KEY,
    "1",
  );
  if (!persisted) {
    sessionFallbackDismissed = true;
  }
  notifyListeners();
}

export function subscribeAnniversaryDismissed(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function resetAnniversarySessionFallback(): void {
  sessionFallbackDismissed = false;
  notifyListeners();
}

// Deterministic confetti table transcribed from the approved design spec
// (16 far pieces + 18 near pieces = 34 total). Fixed values avoid SSR hydration
// mismatches and eliminate any runtime randomness.
export const ANNIVERSARY_CONFETTI_PIECES: readonly AnniversaryConfettiPiece[] =
  Object.freeze([
    // Far layer (16 smaller, softer, slightly blurred pieces)
    { id: 1, layer: "far", shape: "strip", tone: "stone", leftPct: 18.2, widthPx: 4, heightPx: 7, dropSec: 15.4, delaySec: -3.3, swaySec: 6.4, flipSec: 3.8, flipDelaySec: -0.5 },
    { id: 2, layer: "far", shape: "strip", tone: "gold", leftPct: 25.6, widthPx: 3, heightPx: 6, dropSec: 14.9, delaySec: -8.7, swaySec: 4.2, flipSec: 4.3, flipDelaySec: -0.7 },
    { id: 3, layer: "far", shape: "strip", tone: "brand", leftPct: 46.6, widthPx: 4, heightPx: 7, dropSec: 13.2, delaySec: -4.3, swaySec: 5.5, flipSec: 4.9, flipDelaySec: -2.3 },
    { id: 4, layer: "far", shape: "strip", tone: "stone", leftPct: 39.5, widthPx: 3, heightPx: 6, dropSec: 13.6, delaySec: -12.6, swaySec: 5.4, flipSec: 3.6, flipDelaySec: -0.9 },
    { id: 5, layer: "far", shape: "strip", tone: "gold", leftPct: 16.7, widthPx: 3, heightPx: 7, dropSec: 17.3, delaySec: -4.1, swaySec: 6.3, flipSec: 4.9, flipDelaySec: -2.3 },
    { id: 6, layer: "far", shape: "strip", tone: "peach", leftPct: 94.4, widthPx: 3, heightPx: 6, dropSec: 15.8, delaySec: -8.8, swaySec: 5.2, flipSec: 4.7, flipDelaySec: -0.5 },
    { id: 7, layer: "far", shape: "strip", tone: "peach", leftPct: 43.8, widthPx: 4, heightPx: 7, dropSec: 15.5, delaySec: -4.9, swaySec: 5.5, flipSec: 4.6, flipDelaySec: -0.1 },
    { id: 8, layer: "far", shape: "strip", tone: "gold", leftPct: 17.6, widthPx: 4, heightPx: 6, dropSec: 15.5, delaySec: -8.5, swaySec: 6.2, flipSec: 4.1, flipDelaySec: -1.7 },
    { id: 9, layer: "far", shape: "strip", tone: "peach", leftPct: 59.1, widthPx: 3, heightPx: 6, dropSec: 16.3, delaySec: -10.2, swaySec: 6.5, flipSec: 4.4, flipDelaySec: -1.1 },
    { id: 10, layer: "far", shape: "strip", tone: "peach", leftPct: 33.0, widthPx: 3, heightPx: 6, dropSec: 13.3, delaySec: -10.8, swaySec: 6.3, flipSec: 4.2, flipDelaySec: -0.5 },
    { id: 11, layer: "far", shape: "strip", tone: "brand", leftPct: 71.6, widthPx: 3, heightPx: 7, dropSec: 17.6, delaySec: -2.9, swaySec: 6.2, flipSec: 3.8, flipDelaySec: -0.9 },
    { id: 12, layer: "far", shape: "strip", tone: "cream", leftPct: 40.2, widthPx: 3, heightPx: 6, dropSec: 13.8, delaySec: -1.0, swaySec: 6.4, flipSec: 4.6, flipDelaySec: -0.2 },
    { id: 13, layer: "far", shape: "strip", tone: "peach", leftPct: 6.4, widthPx: 4, heightPx: 6, dropSec: 15.1, delaySec: -2.6, swaySec: 4.2, flipSec: 4.8, flipDelaySec: -2.2 },
    { id: 14, layer: "far", shape: "strip", tone: "cream", leftPct: 16.7, widthPx: 4, heightPx: 6, dropSec: 14.3, delaySec: -13.7, swaySec: 5.6, flipSec: 4.9, flipDelaySec: -0.1 },
    { id: 15, layer: "far", shape: "strip", tone: "cream", leftPct: 95.0, widthPx: 3, heightPx: 7, dropSec: 16.0, delaySec: -6.8, swaySec: 5.7, flipSec: 2.9, flipDelaySec: -0.6 },
    { id: 16, layer: "far", shape: "strip", tone: "peach", leftPct: 62.4, widthPx: 3, heightPx: 6, dropSec: 14.9, delaySec: -1.9, swaySec: 6.1, flipSec: 3.4, flipDelaySec: -1.4 },

    // Near layer (14 slender 4x11-15px strips + 4 5x5px dots)
    { id: 17, layer: "near", shape: "dot", tone: "gold", leftPct: 27.0, widthPx: 5, heightPx: 5, dropSec: 9.7, delaySec: -6.6, swaySec: 6.3, flipSec: 2.9, flipDelaySec: -0.3 },
    { id: 18, layer: "near", shape: "strip", tone: "brand", leftPct: 42.4, widthPx: 4, heightPx: 11, dropSec: 8.1, delaySec: -3.6, swaySec: 4.4, flipSec: 3.3, flipDelaySec: -1.5 },
    { id: 19, layer: "near", shape: "strip", tone: "gold", leftPct: 32.8, widthPx: 4, heightPx: 13, dropSec: 9.6, delaySec: -8.5, swaySec: 5.9, flipSec: 4.7, flipDelaySec: -0.6 },
    { id: 20, layer: "near", shape: "strip", tone: "brand", leftPct: 22.0, widthPx: 4, heightPx: 15, dropSec: 10.2, delaySec: -0.5, swaySec: 6.1, flipSec: 3.5, flipDelaySec: 0 },
    { id: 21, layer: "near", shape: "strip", tone: "peach", leftPct: 91.3, widthPx: 4, heightPx: 13, dropSec: 11.1, delaySec: -1.9, swaySec: 6.1, flipSec: 4.1, flipDelaySec: -2.0 },
    { id: 22, layer: "near", shape: "dot", tone: "peach", leftPct: 78.9, widthPx: 5, heightPx: 5, dropSec: 9.0, delaySec: -1.4, swaySec: 6.2, flipSec: 4.5, flipDelaySec: -1.6 },
    { id: 23, layer: "near", shape: "strip", tone: "peach", leftPct: 52.1, widthPx: 4, heightPx: 11, dropSec: 10.2, delaySec: -0.6, swaySec: 5.8, flipSec: 3.3, flipDelaySec: -1.2 },
    { id: 24, layer: "near", shape: "strip", tone: "peach", leftPct: 74.1, widthPx: 4, heightPx: 15, dropSec: 11.0, delaySec: -2.1, swaySec: 5.8, flipSec: 3.5, flipDelaySec: -0.5 },
    { id: 25, layer: "near", shape: "strip", tone: "cream", leftPct: 34.2, widthPx: 4, heightPx: 13, dropSec: 8.4, delaySec: -0.6, swaySec: 4.2, flipSec: 4.1, flipDelaySec: -1.5 },
    { id: 26, layer: "near", shape: "strip", tone: "cream", leftPct: 3.1, widthPx: 4, heightPx: 15, dropSec: 10.8, delaySec: -5.1, swaySec: 5.5, flipSec: 3.1, flipDelaySec: -0.2 },
    { id: 27, layer: "near", shape: "dot", tone: "cream", leftPct: 6.0, widthPx: 5, heightPx: 5, dropSec: 9.7, delaySec: -2.4, swaySec: 6.1, flipSec: 3.7, flipDelaySec: -1.1 },
    { id: 28, layer: "near", shape: "strip", tone: "brand", leftPct: 25.7, widthPx: 4, heightPx: 13, dropSec: 9.3, delaySec: -2.1, swaySec: 6.7, flipSec: 3.8, flipDelaySec: -0.1 },
    { id: 29, layer: "near", shape: "strip", tone: "stone", leftPct: 52.3, widthPx: 4, heightPx: 15, dropSec: 10.4, delaySec: -2.2, swaySec: 5.3, flipSec: 4.4, flipDelaySec: -2.1 },
    { id: 30, layer: "near", shape: "strip", tone: "peach", leftPct: 64.3, widthPx: 4, heightPx: 15, dropSec: 9.0, delaySec: -4.3, swaySec: 5.5, flipSec: 3.5, flipDelaySec: -1.5 },
    { id: 31, layer: "near", shape: "strip", tone: "gold", leftPct: 55.7, widthPx: 4, heightPx: 11, dropSec: 8.6, delaySec: -1.7, swaySec: 6.6, flipSec: 3.9, flipDelaySec: -0.2 },
    { id: 32, layer: "near", shape: "dot", tone: "cream", leftPct: 9.3, widthPx: 5, heightPx: 5, dropSec: 9.2, delaySec: -8.7, swaySec: 6.2, flipSec: 5.0, flipDelaySec: -0.4 },
    { id: 33, layer: "near", shape: "strip", tone: "gold", leftPct: 18.4, widthPx: 4, heightPx: 13, dropSec: 8.8, delaySec: -3.0, swaySec: 5.9, flipSec: 2.8, flipDelaySec: -0.5 },
    { id: 34, layer: "near", shape: "strip", tone: "stone", leftPct: 4.0, widthPx: 4, heightPx: 15, dropSec: 9.0, delaySec: -7.6, swaySec: 4.5, flipSec: 3.2, flipDelaySec: -0.5 },
  ]);
