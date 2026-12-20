"use client";

import type { StageOverlayInstruction } from "./types";

function normalizeCoordPct(value: number | undefined, fallbackPct: number): number {
  if (typeof value !== "number" || Number.isNaN(value)) return fallbackPct;
  const pct = value > 1 ? value : value * 100;
  return Math.max(5, Math.min(95, pct));
}

function normalizeSizePct(value: number | undefined, fallbackPct: number): number {
  if (typeof value !== "number" || Number.isNaN(value)) return fallbackPct;
  const pct = value > 1 ? value : value * 100;
  return Math.max(12, Math.min(85, pct));
}

export default function StageOverlaySvg({
  overlay,
}: {
  overlay: StageOverlayInstruction | null;
}) {
  if (!overlay || overlay.action === "clear") {
    return null;
  }

  const cx = normalizeCoordPct(overlay.target.x, 50);
  const cy = normalizeCoordPct(overlay.target.y, 50);
  const w = normalizeSizePct(overlay.target.w ?? overlay.target.width, 36);
  const h = normalizeSizePct(overlay.target.h ?? overlay.target.height, 32);
  const topLabelPct = cy - (overlay.action === "laser" ? 6 : h / 2 + 4);
  const placeLabelBelow = topLabelPct < 12;
  const labelTopPct = placeLabelBelow
    ? Math.min(92, cy + (overlay.action === "laser" ? 6 : h / 2 + 3))
    : Math.max(8, topLabelPct);

  return (
    <div
      data-testid="stage-overlay-svg"
      data-overlay-action={overlay.action}
      className="pointer-events-none absolute inset-0 z-20 overflow-hidden"
    >
      {overlay.action === "spotlight" ? (
        <div
          data-testid="stage-overlay-spotlight"
          style={{
            left: `${cx}%`,
            top: `${cy}%`,
            width: `${w}%`,
            height: `${h}%`,
            boxShadow:
              "0 0 0 9999px rgba(20, 18, 16, 0.28), 0 0 0 4px rgba(176, 80, 30, 0.20)",
          }}
          className="absolute -translate-x-1/2 -translate-y-1/2 rounded-3xl border-2 border-[var(--primary)] transition-all duration-300"
        />
      ) : null}

      {overlay.action === "laser" ? (
        <div
          style={{ left: `${cx}%`, top: `${cy}%` }}
          className="absolute -translate-x-1/2 -translate-y-1/2 transition-all duration-300"
        >
          <span className="relative flex h-4 w-4 items-center justify-center">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[var(--primary)]/35" />
            <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[var(--primary)] ring-2 ring-[var(--card)] shadow-sm" />
          </span>
        </div>
      ) : null}

      {overlay.action === "annotate" ? (
        <div
          data-testid="stage-overlay-annotate"
          style={{
            left: `${cx}%`,
            top: `${cy}%`,
            width: `${w}%`,
            height: `${h}%`,
            boxShadow:
              "0 0 0 9999px rgba(20, 18, 16, 0.24), 0 0 0 4px rgba(176, 80, 30, 0.18)",
          }}
          className="absolute -translate-x-1/2 -translate-y-1/2 rounded-2xl border-2 border-[var(--primary)] bg-[var(--primary)]/[0.04] transition-all duration-300"
        />
      ) : null}

      {overlay.label ? (
        <div
          style={{
            left: `${cx}%`,
            top: `${labelTopPct}%`,
          }}
          className={`absolute -translate-x-1/2 ${
            placeLabelBelow ? "" : "-translate-y-full"
          } rounded-full bg-[var(--primary)] px-3 py-1 text-[12px] font-medium text-[var(--primary-foreground)] shadow-md whitespace-nowrap`}
        >
          {overlay.label}
        </div>
      ) : null}
    </div>
  );
}
