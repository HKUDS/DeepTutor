import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ fetch: vi.fn() }));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));

import { runProviderConnectionTest } from "@/lib/provider-connection-test";

const probeInput = {
  binding: "custom",
  base_url: "https://example.test/v1",
  api_key: ["***", "***"],
  service: "llm" as const,
};

beforeEach(() => {
  mocks.fetch.mockReset();
});

it("uses the registered test-provider endpoint when no model is selected", async () => {
  mocks.fetch.mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ status: "connected", models: [{ id: "m1" }] }),
  });

  const result = await runProviderConnectionTest({ probeInput });

  expect(mocks.fetch).toHaveBeenCalledTimes(1);
  expect(mocks.fetch.mock.calls[0][0]).toBe("/api/settings/test-provider");
  expect(result).toMatchObject({ ok: true, status: "connected", modelCount: 1 });
});

it("reports an auth failure from the no-model probe", async () => {
  mocks.fetch.mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ status: "auth_error", models: [] }),
  });

  const result = await runProviderConnectionTest({ probeInput });

  expect(result).toMatchObject({ ok: false, status: "auth_error", modelCount: 0 });
});
