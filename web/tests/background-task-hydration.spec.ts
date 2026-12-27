import { afterEach, describe, expect, it, vi } from "vitest";

import { getBackgroundTasks } from "@/lib/session-api";

describe("background task hydration contract", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("exposes the parent overview endpoint used on load, refresh, and switch", () => {
    expect(getBackgroundTasks.name).toBe("getBackgroundTasks");
    expect(String(getBackgroundTasks)).toContain("background-tasks");
  });

  it("normalizes empty or partial overview payloads without missing tasks", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response("{}", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    await expect(getBackgroundTasks("parent-1")).resolves.toEqual({
      parent_session_id: "parent-1",
      active_count: 0,
      limit: 3,
      tasks: [],
    });
  });
});
