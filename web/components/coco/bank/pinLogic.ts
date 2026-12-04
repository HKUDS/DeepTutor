import type { NotebookCategory } from "@/lib/notebook-api";

/**
 * Tags on the question bank's tag bar: the pinned ones in pin order, plus the
 * one being viewed (picked from the tag list) so the active filter is visible.
 * Pins of deleted tags are skipped.
 */
export function barTags(
  categories: NotebookCategory[],
  pinnedIds: number[],
  activeId: number | null,
): NotebookCategory[] {
  const byId = new Map(categories.map((c) => [c.id, c]));
  const shown = pinnedIds.flatMap((id) => byId.get(id) ?? []);
  const active = activeId === null ? undefined : byId.get(activeId);
  return active && !pinnedIds.includes(active.id) ? [...shown, active] : shown;
}

export function togglePin(pinnedIds: number[], id: number): number[] {
  return pinnedIds.includes(id)
    ? pinnedIds.filter((item) => item !== id)
    : [...pinnedIds, id];
}

/** Move a pin one place left (-1) or right (1) on the bar. */
export function movePin(
  pinnedIds: number[],
  id: number,
  step: -1 | 1,
): number[] {
  const from = pinnedIds.indexOf(id);
  const to = from + step;
  if (from < 0 || to < 0 || to >= pinnedIds.length) return pinnedIds;
  const next = [...pinnedIds];
  [next[from], next[to]] = [next[to], next[from]];
  return next;
}

export function matchTags(
  categories: NotebookCategory[],
  query: string,
): NotebookCategory[] {
  const needle = query.trim().toLowerCase();
  return needle
    ? categories.filter((c) => c.name.toLowerCase().includes(needle))
    : categories;
}
