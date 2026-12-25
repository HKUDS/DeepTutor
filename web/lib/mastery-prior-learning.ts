import { masteryJson, type PriorLearningCandidate } from "./learning-api";

// Kept out of learning-api: the sidebar loads that module on every route, and
// only the new-goal wizard needs this request.

export interface PriorLearningPreview {
  candidates: PriorLearningCandidate[];
  /** Points of the chosen topics that come after this page. */
  remaining: number;
}

/** Points shown per topic on each page; mirrors PREVIEW_PAGE_SIZE on the server. */
export const PRIOR_LEARNING_PAGE_SIZE = 8;

export function previewPriorLearning(
  pathIds: string[],
  goal: string,
  offset = 0,
): Promise<PriorLearningPreview> {
  return masteryJson(
    "/api/mastery-paths/topics/reference-preview",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path_ids: pathIds, goal, offset }),
    },
    "preview prior learning",
  );
}
