import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { ProviderSetupModal } from "@/components/settings/ProviderSetupModal";
import type { Catalog } from "@/lib/model-catalog-types";
import type {
  ProviderSource,
  RegistryEdit,
} from "@/lib/provider-registry";
import type {
  ConnectionTarget,
  ProviderOption,
  ServiceName,
  SettingsContextValue,
} from "@/features/settings/store/SettingsStore";

const mocks = vi.hoisted(() => ({
  settings: {} as SettingsContextValue,
  fetch: vi.fn(),
  saves: [] as RegistryEdit[],
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_, name) => String(args?.[name] ?? name)),
    i18n: { resolvedLanguage: "en", language: "en" },
  }),
}));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => mocks.settings,
}));

const SERVICES: ServiceName[] = [
  "llm",
  "task",
  "embedding",
  "search",
  "tts",
  "stt",
  "imagegen",
  "videogen",
];

const PROVIDERS = {
  llm: [
    {
      value: "custom",
      label: "Custom",
      base_url: "",
      requires_api_key: false,
    },
  ] as ProviderOption[],
  task: [],
  embedding: [],
  search: [],
  tts: [],
  stt: [],
  imagegen: [],
  videogen: [],
} as Record<ServiceName, ProviderOption[]>;

const TARGETS: ConnectionTarget[] = [];

function emptyServices(): Catalog["services"] {
  return Object.fromEntries(
    SERVICES.map((service) => [
      service,
      { active_profile_id: null, active_model_id: null, profiles: [] },
    ]),
  ) as unknown as Catalog["services"];
}

function sharedProviderCatalog(
  options: {
    apiKey?: unknown;
    taskOverrides?: Record<string, unknown>;
  } = {},
): Catalog {
  const services = emptyServices();
  const connection = {
    id: "acct",
    name: "Acct",
    provider: "custom",
    api_key: (options.apiKey ?? "***") as string,
    base_url: "https://example.test/v1",
    api_version: "",
  };
  services.llm = {
    active_profile_id: "p1",
    active_model_id: "m1",
    profiles: [
      {
        id: "p1",
        name: "Acct",
        binding: "custom",
        provider_ref: { connection_id: "acct" },
        api_key: connection.api_key,
        base_url: "",
        api_version: "",
        models: [{ id: "m1", name: "One", model: "model-one" }],
      },
      {
        id: "p2",
        name: "Acct",
        binding: "custom",
        provider_ref: { connection_id: "acct" },
        api_key: connection.api_key,
        base_url: "",
        api_version: "",
        models: [{ id: "m2", name: "Two", model: "model-two" }],
      },
    ],
  };
  services.task = {
    active_profile_id: null,
    active_model_id: null,
    profiles: [],
    ...(options.taskOverrides
      ? { overrides: options.taskOverrides }
      : {}),
  } as unknown as Catalog["services"]["task"];
  return { version: 1, connections: [connection], services };
}

function sourceFor(catalog: Catalog): ProviderSource {
  const connection = catalog.connections![0];
  return {
    id: "connection:acct",
    ref: { connection_id: "acct" },
    name: connection.name,
    provider: connection.provider,
    source: connection,
  };
}

function renderModal(catalog: Catalog) {
  mocks.settings = {
    catalog,
    draft: catalog,
    providers: PROVIDERS,
    connectionTargets: TARGETS,
    catalogEditable: true,
    settingsLoading: false,
    applying: false,
    saveRegistry: async (edit: RegistryEdit) => {
      mocks.saves.push(edit);
      return true;
    },
  } as unknown as SettingsContextValue;
  return render(
    <ProviderSetupModal
      isOpen
      source={sourceFor(catalog)}
      onClose={vi.fn()}
    />,
  );
}

function jsonResponse(payload: unknown) {
  return {
    ok: true,
    status: 200,
    json: async () => payload,
  };
}

beforeEach(() => {
  mocks.fetch.mockReset();
  mocks.saves = [];
  mocks.fetch.mockImplementation(async (url: string) => {
    if (url === "/api/settings/model-capabilities") {
      return jsonResponse({
        defaults: {
          tools: true,
          vision: false,
          json_output: true,
          context_window: null,
        },
      });
    }
    if (url === "/api/settings/test-provider") {
      return jsonResponse({ status: "connected", models: [] });
    }
    if (url === "/api/settings/tests/llm/start") {
      return jsonResponse({ run_id: "run-1" });
    }
    if (url === "/api/settings/tests/llm/run-1/events") {
      const encoder = new TextEncoder();
      const body = new ReadableStream({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              'data: {"type":"response","message":"OK"}\n\n' +
                'data: {"type":"completed","message":"done"}\n\n',
            ),
          );
          controller.close();
        },
      });
      return { ok: true, status: 200, body };
    }
    return jsonResponse({});
  });
});

it("keeps each shared-provider model in its original profile when saving", async () => {
  const catalog = sharedProviderCatalog();
  renderModal(catalog);

  fireEvent.click(screen.getByText("modelHub.saveService"));

  await waitFor(() => {
    expect(mocks.saves.some((edit) => edit.kind === "model")).toBe(true);
  });
  const modelSaves = mocks.saves.filter((edit) => edit.kind === "model");
  expect(modelSaves).toHaveLength(2);
  const byProfile = Object.fromEntries(
    modelSaves.map((edit) => [
      edit.profile_id,
      edit.models?.map((model) => model.id),
    ]),
  );
  expect(byProfile).toEqual({ p1: ["m1"], p2: ["m2"] });
});

it("refuses to remove a model pinned by a task override", async () => {
  const catalog = sharedProviderCatalog({
    taskOverrides: {
      session_title: {
        mode: "reference",
        selection: { profile_id: "p1", model_id: "m1" },
      },
    },
  });
  renderModal(catalog);

  fireEvent.click(screen.getAllByLabelText("Remove model")[0]);
  fireEvent.click(screen.getByText("modelHub.saveService"));

  expect(
    await screen.findByText(
      "Choose another background task model before removing this model.",
    ),
  ).toBeTruthy();
  expect(mocks.saves).toHaveLength(0);
});

it("preserves an API key pool when testing a selected model", async () => {
  const catalog = sharedProviderCatalog({ apiKey: ["***", "***"] });
  renderModal(catalog);

  fireEvent.click(screen.getByText("modelHub.testConnectionBtn"));

  await waitFor(() => {
    expect(
      mocks.fetch.mock.calls.some(
        ([url]) => url === "/api/settings/tests/llm/start",
      ),
    ).toBe(true);
  });
  const startCall = mocks.fetch.mock.calls.find(
    ([url]) => url === "/api/settings/tests/llm/start",
  )!;
  const body = JSON.parse(String(startCall[1].body)) as {
    catalog: Catalog;
  };
  const diagnosticProfile = body.catalog.services.llm.profiles.find((profile) =>
    profile.id.startsWith("__diag_profile_"),
  );
  expect(diagnosticProfile?.api_key).toEqual(["***", "***"]);
  expect(body.catalog.connections?.[0].api_key).toEqual(["***", "***"]);
});

it("preserves the active profile and model default when duplicate remote model names exist", async () => {
  const catalog = sharedProviderCatalog();
  catalog.services.llm.profiles[0].models[0].model = "gpt-4o";
  catalog.services.llm.profiles[1].models[0].model = "gpt-4o";
  catalog.services.llm.active_profile_id = "p2";
  catalog.services.llm.active_model_id = "m2";

  renderModal(catalog);
  fireEvent.click(screen.getByText("modelHub.saveService"));

  await waitFor(() => {
    expect(mocks.saves.some((edit) => edit.kind === "default")).toBe(true);
  });

  const modelSaves = mocks.saves.filter((edit) => edit.kind === "model");
  expect(modelSaves).toEqual([
    expect.objectContaining({ profile_id: "p1", default_id: undefined }),
    expect.objectContaining({ profile_id: "p2", default_id: "m2" }),
  ]);
  expect(mocks.saves).toContainEqual({
    kind: "default",
    service: "llm",
    profile_id: "p2",
    model_id: "m2",
  });
});

it("keeps a saved API key pool as an array when one key is edited", async () => {
  const catalog = sharedProviderCatalog({ apiKey: ["***", "***"] });
  renderModal(catalog);

  const secondKey = screen.getByLabelText("API key 2");
  fireEvent.change(secondKey, { target: { value: "sk-new-key" } });
  fireEvent.click(screen.getByText("modelHub.saveService"));

  await waitFor(() => {
    expect(mocks.saves.some((edit) => edit.kind === "provider")).toBe(true);
  });
  const providerSave = mocks.saves.find((edit) => edit.kind === "provider")!;
  expect(providerSave.fields?.api_key).toEqual(["***", "sk-new-key"]);
});

it("keeps the unchanged key pool when saving without edits", async () => {
  const catalog = sharedProviderCatalog({ apiKey: ["***", "***"] });
  renderModal(catalog);

  expect(screen.getByLabelText("API key 1")).toBeTruthy();
  expect(screen.getByLabelText("API key 2")).toBeTruthy();
  fireEvent.click(screen.getByText("modelHub.saveService"));

  await waitFor(() => {
    expect(mocks.saves.some((edit) => edit.kind === "provider")).toBe(true);
  });
  const providerSave = mocks.saves.find((edit) => edit.kind === "provider")!;
  expect(providerSave.fields?.api_key).toEqual(["***", "***"]);
});

it("keeps a metadata context window when no fresh discovery can confirm it", async () => {
  const catalog = sharedProviderCatalog();
  catalog.services.llm.profiles[0].models[0] = {
    ...catalog.services.llm.profiles[0].models[0],
    context_window: "200000",
    context_window_source: "metadata",
  };
  renderModal(catalog);

  fireEvent.click(screen.getByText("modelHub.saveService"));

  await waitFor(() => {
    expect(mocks.saves.some((edit) => edit.kind === "model")).toBe(true);
  });
  const p1Save = mocks.saves.find(
    (edit) => edit.kind === "model" && edit.profile_id === "p1",
  )!;
  expect(p1Save.models?.[0].context_window).toBe("200000");
  expect(p1Save.models?.[0].context_window_source).toBe("metadata");
});

it("shows manual-entry guidance instead of Connected · 0 models when listing is unavailable", async () => {
  mocks.fetch.mockImplementation(async (url: string) => {
    if (url === "/api/settings/test-provider") {
      return jsonResponse({
        status: "unavailable",
        http_status: 404,
        models: [],
      });
    }
    if (url === "/api/settings/model-capabilities") {
      return jsonResponse({
        defaults: {
          tools: true,
          vision: false,
          json_output: true,
          context_window: null,
        },
      });
    }
    return jsonResponse({});
  });

  const catalog = sharedProviderCatalog();
  mocks.settings = {
    catalog,
    draft: catalog,
    providers: PROVIDERS,
    connectionTargets: TARGETS,
    catalogEditable: true,
    settingsLoading: false,
    applying: false,
    saveRegistry: async (edit: RegistryEdit) => {
      mocks.saves.push(edit);
      return true;
    },
  } as unknown as SettingsContextValue;

  render(
    <ProviderSetupModal
      isOpen
      source={null}
      initialVendor="custom"
      onClose={vi.fn()}
    />,
  );

  fireEvent.change(screen.getByPlaceholderText("Custom"), {
    target: { value: "My Custom Endpoint" },
  });
  fireEvent.change(
    screen.getByPlaceholderText("modelHub.urlPlaceholder"),
    { target: { value: "https://no-models-endpoint.test/v1" } },
  );
  fireEvent.click(screen.getByText("modelHub.testConnectionBtn"));

  const statusBanner = await screen.findByRole("status");
  expect(statusBanner.textContent).toContain("modelHub.probeFailedManualHint");
  expect(statusBanner.textContent).not.toContain("modelHub.testConnectedCount");

  // Manual model entry remains available after an inconclusive listing probe.
  fireEvent.change(
    screen.getByLabelText("modelHub.customModelPlaceholder"),
    { target: { value: "manual-model-1" } },
  );
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
  expect(screen.getAllByText("manual-model-1").length).toBeGreaterThan(0);
});
