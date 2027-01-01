/** What every kind of listed source has. */
export interface ListedSource {
  id: string;
  last_synced_at: string;
}

/** A source request, with what is needed to look for it in a fresh list. */
export type SourceChange<S extends ListedSource> =
  | {
      action: "add";
      name: string;
      isSame: (source: S) => boolean;
      /** The server keeps the old settings when a source is added again. */
      hasSettings: (source: S) => boolean;
    }
  | { action: "remove"; name: string; sourceId: string }
  /** `syncedAt` holds each source's last sync before the request, by ID. */
  | { action: "sync"; name: ""; syncedAt: Record<string, string> };

/**
 * - `confirmed`: the list shows the change.
 * - `different`: the source is listed, but not with the requested settings.
 * - `unconfirmed`: the list does not show it. The server may still be working.
 * - `empty`: nothing is listed. The server also answers this when it cannot
 *   read its records, so it proves nothing, not even a removal.
 */
export type SourceOutcome = "confirmed" | "different" | "unconfirmed" | "empty";

export function sourceOutcome<S extends ListedSource>(
  change: SourceChange<S>,
  sources: S[],
): SourceOutcome {
  if (sources.length === 0) return "empty";

  if (change.action === "add") {
    const source = sources.find(change.isSame);
    if (!source) return "unconfirmed";
    return change.hasSettings(source) ? "confirmed" : "different";
  }

  if (change.action === "remove") {
    const { sourceId } = change;
    return sources.some((source) => source.id === sourceId)
      ? "unconfirmed"
      : "confirmed";
  }

  const { syncedAt } = change;
  const newer = sources.some(
    ({ id, last_synced_at }) =>
      id in syncedAt && last_synced_at && last_synced_at !== syncedAt[id],
  );
  return newer ? "confirmed" : "unconfirmed";
}

export function lastSyncTimes(sources: ListedSource[]): Record<string, string> {
  return Object.fromEntries(
    sources.map((source) => [source.id, source.last_synced_at]),
  );
}
