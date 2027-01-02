import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { StudyOutline } from "@/components/space/learning/StudyOutline";
import { masteryStudyWaypoint } from "@/lib/mastery-study-waypoint";
import { manualTopic } from "./fixtures/mastery-manual";

it("selects an unfinished point only when the study session allows changes", () => {
  const select = vi.fn();
  const props = { topic: manualTopic, currentPointId: "kp1", collapsed: false, onToggleCollapsed: vi.fn() };
  const { rerender } = render(<StudyOutline {...props} onSelectPoint={select} />);
  const point = screen.getByRole("button", { name: "Truth tables" });
  fireEvent.click(point);
  expect(select).toHaveBeenCalledWith("kp2");
  expect(screen.getByRole("button", { name: "Equivalent explanations" })).toBeDisabled();
  rerender(<StudyOutline {...props} />);
  expect(point).toBeDisabled();
});

it("follows a saved selection only in its study session and respects pending questions", () => {
  const topic = { ...manualTopic, study_selections: { session: "kp2" } };
  expect(masteryStudyWaypoint(topic, "", "study", "session", []).id).toBe("kp2");
  expect(masteryStudyWaypoint(topic, "", "study", "other", []).id).toBe("kp1");
  expect(masteryStudyWaypoint(topic, "", "outline", "session", []).id).toBe("kp1");
  const next = { ...topic.next, action: "answer_pending", session_id: "session" };
  expect(masteryStudyWaypoint({ ...topic, next }, "", "study", "session", []).id).toBe("kp1");
});
