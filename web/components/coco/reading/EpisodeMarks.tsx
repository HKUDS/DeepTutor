"use client";

/**
 * Progress marks on a reading collection's file list: which episode is
 * watched, how far a started one is, and which one to watch next. Mounted by
 * web/components/reading/library/ReadingFolder.tsx.
 */
import { useEffect, useState } from "react";

import { type EpisodeMark, fetchEpisodeMarks } from "../progress/api";

export type EpisodeMarks = ReadonlyMap<string, EpisodeMark>;

interface MarkedMaterial {
  material_id: string;
  render_mode: string;
}

const EMPTY: EpisodeMarks = new Map();

const isMedia = (material: MarkedMaterial): boolean =>
  material.render_mode === "video" || material.render_mode === "audio";

/** Marks for the current account; empty until loaded or if they cannot be read. */
export function useEpisodeMarks(): EpisodeMarks {
  const [marks, setMarks] = useState<EpisodeMarks>(EMPTY);
  useEffect(() => {
    let live = true;
    fetchEpisodeMarks()
      .then((rows) => {
        if (live) setMarks(new Map(rows.map((row) => [row.material_id, row])));
      })
      // The marks only decorate the list; without them it works as before.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);
  return marks;
}

/** The first video in list order not yet watched, or null when all are. */
export function nextEpisode(materials: MarkedMaterial[], marks: EpisodeMarks): string | null {
  const next = materials.find(
    (material) => isMedia(material) && marks.get(material.material_id)?.status !== "watched",
  );
  return next ? next.material_id : null;
}

const percent = (fraction: number): number => Math.round(fraction * 100);

export function EpisodeMarkBadge({
  material,
  marks,
  next,
}: {
  material: MarkedMaterial;
  marks: EpisodeMarks;
  next: boolean;
}) {
  if (!isMedia(material)) return null;
  const mark = marks.get(material.material_id);
  const started = mark?.status === "started";
  return (
    <span className="flex shrink-0 items-center gap-2 text-[11px]">
      {next && (
        <span className="rounded-full bg-amber-100 px-2 py-0.5 font-medium text-amber-800">
          {started ? "接着看" : "下一集"}
        </span>
      )}
      {mark?.status === "watched" && (
        <span className="font-medium text-emerald-600">✓ 看完</span>
      )}
      {started && (
        <span className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
          <span
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent(mark.fraction)}
            aria-label={`看到 ${percent(mark.fraction)}%`}
            className="h-1 w-12 overflow-hidden rounded-full bg-[var(--muted)]"
          >
            <span
              className="block h-full rounded-full bg-amber-500"
              style={{ width: `${percent(mark.fraction)}%` }}
            />
          </span>
          看到 {percent(mark.fraction)}%
        </span>
      )}
    </span>
  );
}
