import type { MasteryEvent, MasteryTopic } from "@/lib/learning-api";
import type { MasteryMode } from "@/lib/mastery-mode";

export function masteryStudyWaypoint(
  { next, map, reviews, prerequisite_check, study_selections }: Pick<MasteryTopic, "next" | "map" | "reviews" | "prerequisite_check" | "study_selections">,
  fallback: string,
  mode: MasteryMode,
  sessionId: string | null,
  events: readonly MasteryEvent[],
): { id: string; name: string } {
  const fallbackWaypoint = { id: "", name: fallback };
  const points = map.modules.flatMap((module) => module.knowledge_points);
  const pending = next.action === "answer_pending";
  const pendingPoint = pending && sessionId && next.session_id === sessionId
    ? points.find((point) => point.id === next.knowledge_point_id)
    : undefined;

  if (mode === "review") {
    if (pendingPoint?.status === "mastered") {
      return { id: pendingPoint.id, name: pendingPoint.name };
    }
    // A path-wide pending question can mask the queue's first due review.
    const due = reviews.find((review) =>
      review.due && !points.some((point) => point.id === review.knowledge_point_id && point.deferred),
    );
    return due
      ? { id: due.knowledge_point_id, name: due.knowledge_point_name }
      : fallbackWaypoint;
  }

  const openPoints = points.filter((point) => point.status !== "mastered");
  if (mode === "outline") {
    if (!pending && next.knowledge_point_name) {
      return { id: next.knowledge_point_id, name: next.knowledge_point_name };
    }
    const point = openPoints[0];
    return point ? { id: point.id, name: point.name } : fallbackWaypoint;
  }

  const checkOwner = prerequisite_check?.status === "returning"
    ? prerequisite_check.return_session_id
    : prerequisite_check?.check_session_id;
  const checkApplies = Boolean(checkOwner && checkOwner === sessionId);
  if (pendingPoint && (pendingPoint.status !== "mastered" || (checkApplies && prerequisite_check?.focus_id === pendingPoint.id))) {
    return { id: pendingPoint.id, name: pendingPoint.name };
  }
  if (!pending && checkApplies && prerequisite_check?.focus_id && prerequisite_check.status !== "stale") {
    const focus = points.find((point) => point.id === prerequisite_check.focus_id);
    if (focus) return { id: focus.id, name: focus.name };
  }
  // Only current study candidates can be revived by a historical explanation.
  const availablePoints = openPoints.filter((point) => !point.deferred);
  const availableById = new Map(availablePoints.map((point) => [point.id, point]));
  const selected = sessionId && !pending ? study_selections?.[sessionId] : undefined;
  const choice = selected && availableById.get(selected);
  if (choice) return { id: choice.id, name: choice.name };
  const explained = sessionId
    ? events.findLast((event) =>
        event.session_id === sessionId &&
        event.event_type === "objective.explained" &&
        typeof event.payload.knowledge_point_id === "string" &&
        availableById.has(event.payload.knowledge_point_id),
      )
    : undefined;
  const explainedId = explained?.payload.knowledge_point_id;
  const point =
    (typeof explainedId === "string" ? availableById.get(explainedId) : undefined) ??
    (!pending && next.action !== "review" ? availableById.get(next.knowledge_point_id) : undefined) ??
    availablePoints[0] ??
    openPoints[0];
  return point ? { id: point.id, name: point.name } : fallbackWaypoint;
}
