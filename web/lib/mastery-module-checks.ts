import {
  masteryJson,
  type ModuleCheck,
  type ModuleCheckAction,
} from "./learning-api";

// Kept out of learning-api: the sidebar loads that module on every route, and
// only the module check panel needs these requests.

export function fetchModuleChecks(
  pathId: string,
  filters: { module_id?: string; session_id?: string; offset?: number } = {},
): Promise<{ checks: ModuleCheck[]; total: number }> {
  const query = new URLSearchParams();
  if (filters.module_id) query.set("module_id", filters.module_id);
  if (filters.session_id) query.set("session_id", filters.session_id);
  if (filters.offset) query.set("offset", String(filters.offset));
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/module-checks?${query}`,
    undefined,
    "load module checks",
  );
}

export function createModuleCheck(
  pathId: string,
  moduleId: string,
  requestId: string,
  objectiveIds: string[],
): Promise<ModuleCheck> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/modules/${encodeURIComponent(moduleId)}/checks`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: requestId, objective_ids: objectiveIds }),
    },
    "start module check",
  );
}

export function changeModuleCheck(
  pathId: string,
  runId: string,
  action: ModuleCheckAction,
): Promise<ModuleCheck> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/module-checks/${encodeURIComponent(runId)}/actions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    },
    "update module check",
  );
}
