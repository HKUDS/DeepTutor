import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ fetch: vi.fn() }));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));

import {
  buildDiagnosticLlmCatalog,
  runProviderConnectionTest,
} from "@/lib/provider-connection-test";
import type { Catalog } from "@/lib/model-catalog-types";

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

  expect(result).toMatchObject({ ok: false, status: "auth_error" });
  expect(result.modelCount).toBeUndefined();
});

it("distinguishes an inconclusive 404 model listing from a verified empty list", async () => {
  mocks.fetch.mockResolvedValueOnce({
    ok: true,
    status: 200,
    json: async () => ({
      status: "unavailable",
      http_status: 404,
      models: [],
    }),
  });
  const unavailable = await runProviderConnectionTest({ probeInput });
  expect(unavailable).toMatchObject({
    ok: false,
    status: "unavailable",
    httpStatus: 404,
  });
  expect(unavailable.modelCount).toBeUndefined();

  mocks.fetch.mockResolvedValueOnce({
    ok: true,
    status: 200,
    json: async () => ({
      status: "connected",
      http_status: 200,
      models: [],
    }),
  });
  const verifiedEmpty = await runProviderConnectionTest({ probeInput });
  expect(verifiedEmpty).toMatchObject({
    ok: true,
    status: "connected",
    modelCount: 0,
  });
});

it("isolates a disabled provider in a read-only diagnostic catalog without other profiles", () => {
  const empty = { active_profile_id: null, active_model_id: null, profiles: [] };
  const catalog: Catalog = {
    version: 1,
    connections: [
      {
        id: "conn-a",
        name: "Disabled A",
        provider: "custom",
        api_key: "***",
        base_url: "https://a.example.test/v1",
        api_version: "",
        enabled: false,
      },
      {
        id: "conn-b",
        name: "Enabled B",
        provider: "custom",
        api_key: "***",
        base_url: "https://b.example.test/v1",
        api_version: "",
        enabled: true,
      },
    ],
    services: {
      llm: {
        active_profile_id: "p-b",
        active_model_id: "m-b",
        profiles: [
          {
            id: "p-a",
            name: "Disabled A",
            binding: "custom",
            connection_id: "conn-a",
            provider_ref: { connection_id: "conn-a", binding: "custom" },
            api_key: "***",
            base_url: "https://a.example.test/v1",
            api_version: "",
            models: [
              {
                id: "m-a",
                name: "Model A",
                model: "model-a",
                context_window: "64000",
                context_window_source: "manual",
              },
            ],
          },
          {
            id: "p-b",
            name: "Enabled B",
            binding: "custom",
            connection_id: "conn-b",
            provider_ref: { connection_id: "conn-b", binding: "custom" },
            api_key: "***",
            base_url: "https://b.example.test/v1",
            api_version: "",
            models: [{ id: "m-b", name: "Model B", model: "model-b" }],
          },
        ],
      },
      task: empty,
      embedding: empty,
      search: empty,
      tts: empty,
      stt: empty,
      imagegen: empty,
      videogen: empty,
    },
  };

  const diag = buildDiagnosticLlmCatalog({
    catalog,
    source: {
      id: "connection:conn-a",
      ref: { connection_id: "conn-a" },
      name: "Disabled A",
      provider: "custom",
      source: catalog.connections![0],
    },
    model: { wireId: "model-a", displayName: "Model A" },
  });

  expect(diag.connections).toHaveLength(1);
  expect(diag.connections?.[0]).toMatchObject({ id: "conn-a", enabled: true });
  expect(diag.services.llm.profiles).toHaveLength(1);
  expect(diag.services.llm.profiles[0]).toMatchObject({
    read_only: true,
    enabled: true,
    connection_id: "conn-a",
  });
  expect(diag.services.llm.profiles[0].models).toEqual([
    expect.objectContaining({ model: "model-a" }),
  ]);
});
