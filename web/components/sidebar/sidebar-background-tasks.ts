import {
  getBackgroundTasks,
  type ParallelTaskOverview,
  type SessionSummary,
} from "@/lib/session-api";

export async function hydrateParentBackgroundTasks(
  sessions: SessionSummary[],
  isStale: () => boolean,
): Promise<Record<string, ParallelTaskOverview> | null> {
  const parents = sessions.filter(
    (s) => !s.preferences?.archived && !s.preferences?.parent_session_id,
  );
  if (parents.length === 0 || typeof getBackgroundTasks !== "function") {
    return null;
  }
  const nextMap: Record<string, ParallelTaskOverview> = {};
  for (let i = 0; i < parents.length; i += 10) {
    if (isStale()) return null;
    const batch = parents.slice(i, i + 10);
    const entries = await Promise.all(
      batch.map(async (parent) => {
        try {
          const overview = await getBackgroundTasks(parent.session_id);
          return overview ? ([parent.session_id, overview] as const) : null;
        } catch {
          return null;
        }
      }),
    );
    for (const entry of entries) {
      if (entry && entry[1].tasks.length > 0) {
        nextMap[entry[0]] = entry[1];
      }
    }
  }
  if (isStale() || Object.keys(nextMap).length === 0) return null;
  return nextMap;
}
