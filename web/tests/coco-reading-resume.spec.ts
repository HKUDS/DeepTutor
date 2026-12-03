import { afterEach, describe, expect, it } from "vitest";
import {
  consumeFreshConversation,
  pickResumeConversation,
  requestFreshConversation,
} from "@/components/coco/reading/resume";
import type { ReadingConversation } from "@/lib/reading-workspace-api";

function row(
  session_id: string,
  active_material_id: string | null,
  updated_at: number,
): ReadingConversation {
  return {
    workspace_id: "rw_1",
    session_id,
    title: session_id,
    active_material_id,
    created_at: 0,
    updated_at,
  };
}

describe("pickResumeConversation", () => {
  it("picks the latest conversation about the open episode", () => {
    const rows = [row("old5", "ep5", 10), row("new6", "ep6", 99), row("new5", "ep5", 20)];
    expect(pickResumeConversation(rows, "ep5")).toBe("new5");
    expect(pickResumeConversation(rows, "ep6")).toBe("new6");
  });

  it("starts fresh for an episode with no conversation yet", () => {
    expect(pickResumeConversation([row("a", "ep5", 1)], "ep1")).toBeNull();
    expect(pickResumeConversation([row("a", null, 1)], "ep1")).toBeNull();
    expect(pickResumeConversation([row("a", "ep5", 1)], null)).toBeNull();
    expect(pickResumeConversation([], "ep5")).toBeNull();
  });
});

describe("fresh conversation request", () => {
  afterEach(() => window.sessionStorage.clear());

  it("is consumed once, only for its own collection", () => {
    requestFreshConversation("rw_1");
    expect(consumeFreshConversation("rw_2")).toBe(false);
    expect(consumeFreshConversation("rw_1")).toBe(true);
    expect(consumeFreshConversation("rw_1")).toBe(false);
  });
});
