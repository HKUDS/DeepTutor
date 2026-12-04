"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch, apiUrl } from "@/lib/api";
import { listCategories } from "@/lib/notebook-api";
import { movePin, togglePin } from "./pinLogic";

const PINS_URL = "/api/reading/coco/bank/pins";

async function readPins(): Promise<number[] | null> {
  const response = await apiFetch(apiUrl(PINS_URL));
  if (!response.ok) return null;
  const body = (await response.json()) as { pinned?: unknown };
  return Array.isArray(body.pinned)
    ? body.pinned.filter((id): id is number => Number.isInteger(id))
    : [];
}

async function writePins(pinned: number[]): Promise<number[]> {
  const response = await apiFetch(apiUrl(PINS_URL), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pinned }),
  });
  if (!response.ok) throw new Error(`保存固定标签失败（${response.status}）`);
  const body = (await response.json()) as { pinned: number[] };
  return body.pinned;
}

export interface PinnedTags {
  /** null until loaded, or when this account cannot use pins: show every tag. */
  pinnedIds: number[] | null;
  error: string | null;
  toggle: (id: number) => void;
  move: (id: number, step: -1 | 1) => void;
  /** Pin the tag she just created under this name. */
  pinWhenCreated: (name: string) => void;
}

/**
 * The account's pinned question-bank tags, kept on the server so they follow
 * her to any device. Changes show at once and roll back if saving fails.
 */
export function usePinnedTags(): PinnedTags {
  const [pinnedIds, setPinnedIds] = useState<number[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The newest pins, for callbacks that must not go stale between renders.
  const latest = useRef<number[] | null>(null);
  const remember = useCallback((pins: number[] | null) => {
    latest.current = pins;
    setPinnedIds(pins);
  }, []);

  useEffect(() => {
    let live = true;
    readPins()
      .then((pins) => live && remember(pins))
      .catch(() => live && remember(null));
    return () => {
      live = false;
    };
  }, [remember]);

  const save = useCallback(
    (next: number[]) => {
      const before = latest.current;
      if (before === null) return;
      remember(next);
      setError(null);
      writePins(next)
        .then(remember)
        .catch((err: unknown) => {
          remember(before);
          setError(err instanceof Error ? err.message : "保存固定标签失败");
        });
    },
    [remember],
  );

  const toggle = useCallback(
    (id: number) => latest.current && save(togglePin(latest.current, id)),
    [save],
  );
  const move = useCallback(
    (id: number, step: -1 | 1) =>
      latest.current && save(movePin(latest.current, id, step)),
    [save],
  );
  const pinWhenCreated = useCallback(
    (name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return;
      // The create call does not hand back the id; ask for the tag list.
      listCategories()
        .then((all) => {
          const created = all.find((c) => c.name === trimmed);
          const current = latest.current;
          if (created && current && !current.includes(created.id))
            save([...current, created.id]);
        })
        .catch(() => setError("新标签没能自动固定，可以在「标签」里手动固定"));
    },
    [save],
  );

  return { pinnedIds, error, toggle, move, pinWhenCreated };
}
