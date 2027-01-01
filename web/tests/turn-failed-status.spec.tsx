import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { turnFailed } from "@/features/chat/trace/selectors";
import { StreamingStatus } from "@/features/chat/trace/TracePresentation";
import { initI18n } from "@/i18n/init";

initI18n("en");

const event = (type: string, metadata: Record<string, unknown> = {}) => ({
  type, source: "chat", stage: "responding", content: "", timestamp: 1, metadata,
}) as unknown as StreamEvent;
const error = (status: string) => event("error", { turn_terminal: true, status });
const done = (status: string) => event("done", { status });

it.each([
  ["a failed turn", [error("failed"), done("failed")], true],
  ["a failure whose done event is missing", [error("failed")], true],
  ["a stopped turn", [error("cancelled"), done("cancelled")], false],
  ["a finished turn", [done("completed")], false],
  ["a tool error the turn recovered from", [event("error"), done("completed")], false],
  ["a run that succeeded after a failed one", [error("failed"), done("failed"), done("completed")], false],
  ["no ending at all", [event("content")], false],
] as const)("tells failure from any other ending: %s", (_name, events, failed) => {
  expect(turnFailed([...events])).toBe(failed);
});

it.each([
  [[error("failed"), done("failed")], false, "Failed"],
  [[done("completed")], false, "Done"],
  // Still running: an ending in the list belongs to an earlier turn.
  [[done("failed")], true, "DeepTutor Reasoning…"],
] as const)("labels the status line %#", (events, isStreaming, label) => {
  render(<StreamingStatus events={[...events]} isStreaming={isStreaming} expandable showMark={false} />);
  expect(screen.getByText(label)).toBeInTheDocument();
  if (label !== "Done") expect(screen.queryByText("Done")).toBeNull();
});
