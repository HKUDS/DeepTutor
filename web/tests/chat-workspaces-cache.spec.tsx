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

test("resetting the cache drops the previous account's rows", async () => {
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
  const { resetChatWorkspacesCache } = await import("@/lib/chat-workspaces-cache");
  const first = renderHook(() => useChatWorkspaces());
  await waitFor(() => expect(first.result.current.workspaces).toHaveLength(1));

  resetChatWorkspacesCache();
  first.unmount();

  listWorkspaces.mockReturnValue(new Promise(() => {}));
  const second = renderHook(() => useChatWorkspaces());

  expect(second.result.current.workspaces).toHaveLength(0);
});

test("auth invalidation clears the workspace cache", async () => {
  const { readCachedChatWorkspaces, writeCachedChatWorkspaces } = await import(
    "@/lib/chat-workspaces-cache"
  );
  writeCachedChatWorkspaces([
    {
      workspace_id: "ws-anglais",
      display_name: "Anglais",
      kind: "workspace",
      follows_root: false,
      path: "/anglais",
      created_at: "2026-01-01T00:00:00Z",
      status: "ready",
      archived: false,
      error: "",
    },
  ]);

  const { invalidateAuthStatusCache } = await import("@/lib/auth");
  invalidateAuthStatusCache();

  expect(readCachedChatWorkspaces()).toHaveLength(0);
});
