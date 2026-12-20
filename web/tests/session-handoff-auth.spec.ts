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

import {
  completeSessionHandoff,
  evaluateEndpointSecureContext,
  generateBrowserPairingKey,
  redeemQrPairing,
} from "@/lib/session-handoff-api";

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

it("redeemQrPairing shares auth boundary reset with session handoff", async () => {
  mocks.apiFetch.mockResolvedValue({
    ok: true,
    json: async () => ({
      ok: true,
      device: { device_id: "qrdev_1", device_name: "iPhone", endpoint: "https://mac.ts.net" },
      access_token: "tok",
      token_type: "bearer",
    }),
  });

  const res = await redeemQrPairing("code-1234567890abcdef", "p256-spki:abcdef0123456789", "iPhone");
  expect(res.device.device_id).toBe("qrdev_1");
  expect(mocks.invalidate).toHaveBeenCalledTimes(1);
  expect(mocks.broadcast).toHaveBeenCalledTimes(1);
  expect(mocks.fetchStatus).toHaveBeenCalledTimes(1);
});

it("generateBrowserPairingKey falls back cleanly when crypto.subtle is unavailable on HTTP LAN", async () => {
  vi.stubGlobal("window", { isSecureContext: false });
  vi.stubGlobal("crypto", {
    getRandomValues: (arr: Uint8Array) => {
      arr.fill(0xab);
      return arr;
    },
  });

  const key = await generateBrowserPairingKey();
  expect(key.cryptoSubtleAvailable).toBe(false);
  expect(key.isSecureContext).toBe(false);
  expect(key.devicePubkey).toMatch(/^http-lan-ephemeral:[0-9a-f]{48}$/);
  vi.unstubAllGlobals();
});

it("evaluateEndpointSecureContext flags HTTP LAN and 198.18.0.0/15 TUN while passing HTTPS", () => {
  expect(evaluateEndpointSecureContext("https://mac.tail1234.ts.net").crypto_subtle_ready).toBe(true);
  expect(evaluateEndpointSecureContext("http://172.16.235.167:3782").crypto_subtle_ready).toBe(false);
  expect(evaluateEndpointSecureContext("http://198.18.0.1:3782").transport).toBe("tun_fake_ip");
});
