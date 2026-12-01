import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

const listWorkspaces = vi.fn();

vi.mock("@/lib/workspaces-api", () => ({
  listWorkspaces: (...args: unknown[]) => listWorkspaces(...args),
}));

vi.mock("@/lib/session-events", () => ({
  subscribeSessionChanges: () => () => {},
}));

afterEach(() => {
  cleanup();
  listWorkspaces.mockReset();
  vi.resetModules();
});

test("a remounted sidebar keeps the last workspace while it refreshes", async () => {
  const rows = [
    {
      workspace_id: "ws-anglais",
      display_name: "Anglais",
      kind: "workspace",
      status: "ready",
      archived: false,
    },
  ];
  listWorkspaces.mockResolvedValueOnce(rows);

  const { useChatWorkspaces } = await import("@/hooks/useChatWorkspaces");
  const first = renderHook(() => useChatWorkspaces());
  await waitFor(() => expect(first.result.current.workspaces).toHaveLength(1));
  first.unmount();

  // The collapse remounts the menu; its refresh is still in flight.
  listWorkspaces.mockReturnValue(new Promise(() => {}));
  const second = renderHook(() => useChatWorkspaces());

  expect(second.result.current.workspaces[0]?.display_name).toBe("Anglais");
});
