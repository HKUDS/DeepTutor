import { masteryJson, type MasteryMap } from "./learning-api";

export function setMasteryObjectiveOverride(
  pathId: string,
  objectiveId: string,
  mastered: boolean,
  note = "",
): Promise<{ status: string; path_revision: number; map: MasteryMap }> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/objectives/${encodeURIComponent(objectiveId)}/override`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mastered, note }),
    },
    mastered ? "mark objective mastered" : "restore objective assessment",
  );
}

export function deferMasteryObjective(
  pathId: string,
  objectiveId: string,
  note = "",
): Promise<{ status: string; path_revision: number; map: MasteryMap }> {
  return masteryJson(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/objectives/${encodeURIComponent(objectiveId)}/defer`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    },
    "defer objective",
  );
}
