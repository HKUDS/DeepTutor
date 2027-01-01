import {
  masteryJson,
  type MasteryTopic,
  type PrerequisiteCandidate,
} from "./learning-api";

// Kept out of learning-api: the sidebar loads that module on every route, and
// only the prerequisite check panel needs these requests.

export function fetchPrerequisiteCandidates(
  pathId: string,
  originId: string,
  init?: RequestInit,
): Promise<{ origin_id: string; path_revision: number; candidates: PrerequisiteCandidate[] }> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/prerequisite-candidates?origin_id=${encodeURIComponent(originId)}`,
    init,
    "load prerequisite checks",
  );
}

export function updatePrerequisiteCheck(
  pathId: string,
  body: {
    action: "start" | "resume" | "return" | "cancel";
    request_id: string;
    expected_revision: number;
    check_id?: string;
    origin_id?: string;
    prerequisite_id?: string;
    session_id: string;
  },
): Promise<MasteryTopic> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/prerequisite-check`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    "update prerequisite check",
  );
}
