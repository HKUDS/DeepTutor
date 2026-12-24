import { describe, expect, it } from "vitest";

import { getBackgroundTasks } from "@/lib/session-api";

describe("background task hydration contract", () => {
  it("exposes the parent overview endpoint used on load, refresh, and switch", () => {
    expect(getBackgroundTasks.name).toBe("getBackgroundTasks");
    expect(String(getBackgroundTasks)).toContain("background-tasks");
  });
});
