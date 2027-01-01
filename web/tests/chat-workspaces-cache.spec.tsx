import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

vi.mock("@/lib/recovery-principal", () => ({
  RECOVERY_PRINCIPAL_CHANGED: "test-principal-changed",
  recoveryPrincipal: () => "user:test",
  updateRecoveryPrincipal: vi.fn(),
}));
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

test("a superseded response cannot replace a newer workspace list after remount", async () => {
  const row = (display_name: string) => [{ workspace_id: display_name, display_name, kind: "workspace" }];
  let settle: (value: unknown) => void = () => {};
  listWorkspaces.mockReturnValueOnce(new Promise(resolve => { settle = resolve; }));
  const { useChatWorkspaces } = await import("@/hooks/useChatWorkspaces");
  const first = renderHook(() => useChatWorkspaces());
  first.unmount();
  listWorkspaces.mockResolvedValueOnce(row("New workspace"));
  const second = renderHook(() => useChatWorkspaces());
  await waitFor(() => expect(second.result.current.workspaces[0]?.display_name).toBe("New workspace"));
  await act(async () => { settle(row("Old workspace")); });
  second.unmount();
  listWorkspaces.mockReturnValueOnce(new Promise(() => {}));
  const third = renderHook(() => useChatWorkspaces());
  expect(third.result.current.workspaces[0]?.display_name).toBe("New workspace");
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

  act(resetChatWorkspacesCache);
  first.unmount();

  listWorkspaces.mockReturnValue(new Promise(() => {}));
  const second = renderHook(() => useChatWorkspaces());

  expect(second.result.current.workspaces).toHaveLength(0);
});

test("auth invalidation clears the workspace cache", async () => {
  const { readCachedChatWorkspaces, writeCachedChatWorkspaces } = await import(
    "@/lib/chat-workspaces-cache"
  );
  writeCachedChatWorkspaces("user:test", [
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

  expect(readCachedChatWorkspaces("user:test")).toHaveLength(0);
});
