import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  invalidate: vi.fn(),
  broadcast: vi.fn(),
  fetchStatus: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  apiFetch: mocks.apiFetch,
  apiUrl: (path: string) => path,
}));

vi.mock("@/lib/auth", () => ({
  invalidateAuthStatusCache: mocks.invalidate,
  broadcastAuthBoundary: mocks.broadcast,
  fetchAuthStatus: mocks.fetchStatus,
}));

import { completeSessionHandoff } from "@/lib/session-handoff-api";

beforeEach(() => {
  mocks.apiFetch.mockReset().mockResolvedValue({ ok: true });
  mocks.invalidate.mockReset();
  mocks.broadcast.mockReset();
  mocks.fetchStatus.mockReset().mockResolvedValue({
    enabled: true,
    authenticated: true,
    user_id: "account-b",
  });
});

it("resets the auth boundary and resolves the new principal after pairing", async () => {
  await completeSessionHandoff("ticket-1");

  expect(mocks.invalidate).toHaveBeenCalledTimes(1);
  expect(mocks.broadcast).toHaveBeenCalledTimes(1);
  expect(mocks.fetchStatus).toHaveBeenCalledTimes(1);
  expect(mocks.invalidate.mock.invocationCallOrder[0]).toBeLessThan(
    mocks.fetchStatus.mock.invocationCallOrder[0],
  );
});

it("does not clear the current account when the ticket is rejected", async () => {
  mocks.apiFetch.mockResolvedValue({
    ok: false,
    json: async () => ({ detail: "expired" }),
  });

  await expect(completeSessionHandoff("bad")).rejects.toThrow("expired");
  expect(mocks.invalidate).not.toHaveBeenCalled();
  expect(mocks.broadcast).not.toHaveBeenCalled();
  expect(mocks.fetchStatus).not.toHaveBeenCalled();
});
