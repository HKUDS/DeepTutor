import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PrerequisiteCheckPanel } from "@/components/space/learning/PrerequisiteCheckPanel";
import type { MasteryTopic, PrerequisiteCheck } from "@/lib/learning-api";
import { manualTopic } from "./fixtures/mastery-manual";

const { fetchCandidates, updateCheck } = vi.hoisted(() => ({
  fetchCandidates: vi.fn(),
  updateCheck: vi.fn(),
}));
vi.mock("@/lib/learning-api", () => ({
  fetchPrerequisiteCandidates: fetchCandidates,
  updatePrerequisiteCheck: updateCheck,
}));
vi.mock("@/lib/notifications", () => ({ notify: vi.fn() }));
vi.mock("react-i18next", () => {
  const t = (key: string, variables?: Record<string, string>) =>
    variables ? key.replace(/\{\{(\w+)\}\}/g, (_, name: string) => variables[name]) : key;
  return { useTranslation: () => ({ t }) };
});

const learningModule = manualTopic.map.modules[0];
const topic: MasteryTopic = {
  ...manualTopic,
  map: { ...manualTopic.map, modules: [{ ...learningModule, knowledge_points: [
    { ...learningModule.knowledge_points[0], prerequisite_ids: ["kp2"] },
    learningModule.knowledge_points[1],
  ] }] },
};
const check: PrerequisiteCheck = {
  check_id: "check-1", status: "checking", origin_id: "kp1", origin_name: "Equivalent explanations",
  prerequisite_id: "kp2", prerequisite_name: "Truth tables", focus_id: "kp2",
  check_session_id: "first", origin_session_id: "first", return_session_id: "",
};

function mount(current: MasteryTopic, sessionId = "first") {
  const acceptTopic = vi.fn();
  const refreshTopic = vi.fn();
  render(<PrerequisiteCheckPanel topic={current} originId="kp1" sessionId={sessionId} disabled={false} refreshTopic={refreshTopic} acceptTopic={acceptTopic} />);
  return { acceptTopic, refreshTopic };
}

describe("prerequisite check controls", () => {
  it("reads candidates on demand and applies the selected prerequisite's committed state", async () => {
    fetchCandidates.mockResolvedValue({ origin_id: "kp1", path_revision: 1, candidates: [{ knowledge_point_id: "kp2", name: "Truth tables", reason: "unassessed", latest_result: null, assessed_mastered: false }] });
    const updated = { ...topic, path_revision: 2, prerequisite_check: check };
    updateCheck.mockResolvedValue(updated);
    const { acceptTopic } = mount(topic);
    expect(fetchCandidates).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Check prerequisites" }));
    expect(await screen.findByText("No assessment evidence yet")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start check" }));
    await waitFor(() => expect(updateCheck).toHaveBeenCalledWith("manual", expect.objectContaining({ action: "start", expected_revision: 1, origin_id: "kp1", prerequisite_id: "kp2", session_id: "first" })));
    await waitFor(() => expect(acceptTopic).toHaveBeenCalledWith(updated));
  });

  it("resumes the existing check in a new session without replacing its pending card", async () => {
    const current = { ...topic, prerequisite_check: check, next: { ...topic.next, action: "answer_pending", knowledge_point_id: "kp2", session_id: "first" } };
    updateCheck.mockResolvedValue({ ...current, prerequisite_check: { ...check, check_session_id: "second" } });
    mount(current, "second");
    expect(screen.getByRole("button", { name: "Cancel prerequisite check" })).toBeDisabled();
    const resume = screen.getByRole("button", { name: "Continue here" });
    expect(resume).toBeEnabled();
    fireEvent.click(resume);
    await waitFor(() => expect(updateCheck).toHaveBeenCalledWith("manual", expect.objectContaining({ action: "resume", check_id: "check-1", session_id: "second" })));
  });
});
