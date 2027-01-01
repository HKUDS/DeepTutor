import React, { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { LanguageModelWorkspace } from "@/components/settings/LanguageModelWorkspace";
import type {
  Catalog,
  ConnectionTarget,
  ProviderOption,
  ServiceName,
  SettingsContextValue,
} from "@/features/settings/store/SettingsStore";
import { stageRegistryAction, type RegistryEdit } from "@/lib/provider-registry";

const mocks = vi.hoisted(() => ({
  settings: {} as SettingsContextValue,
  fetch: vi.fn(),
  saves: [] as RegistryEdit[],
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_, k) => String(args?.[k] ?? k)),
    i18n: { resolvedLanguage: "zh", language: "zh" },
  }),
}));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => mocks.settings,
}));

vi.mock("@/components/settings/CodexOAuthCard", () => ({
  CodexOAuthCard: () => <div>Codex OAuth Panel</div>,
}));
vi.mock("@/components/settings/GitHubCopilotAuthCard", () => ({
  GitHubCopilotAuthCard: () => <div>Copilot OAuth Panel</div>,
}));
vi.mock("@/components/settings/CodeBuddyAuthCard", () => ({
  CodeBuddyAuthCard: () => <div>CodeBuddy OAuth Panel</div>,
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

function initialCatalog(): Catalog {
  const emptyServices = Object.fromEntries(
    SERVICES.map((service) => [
      service,
      { active_profile_id: null, active_model_id: null, profiles: [] },
    ]),
  ) as unknown as Catalog["services"];

  emptyServices.llm = {
    active_profile_id: "p-deepseek",
    active_model_id: "m-flash",
    profiles: [
      {
        id: "p-deepseek",
        name: "DeepSeek",
        binding: "deepseek",
        provider_ref: { connection_id: "conn-deepseek", binding: "deepseek" },
        api_key: "***",
        base_url: "",
        api_version: "",
        models: [
          { id: "m-flash", name: "deepseek-flash", model: "deepseek-flash" },
          { id: "m-reasoner", name: "deepseek-reasoner", model: "deepseek-reasoner" },
        ],
      },
    ],
  };

  return {
    version: 1,
    connections: [
      {
        id: "conn-deepseek",
        name: "DeepSeek",
        provider: "deepseek",
        api_key: "***",
        base_url: "",
        api_version: "",
      },
    ],
    services: emptyServices,
  };
}

const PROVIDERS = {
  llm: [
    {
      value: "deepseek",
      label: "DeepSeek",
      base_url: "https://api.deepseek.com/v1",
      requires_api_key: true,
    },
    {
      value: "siliconflow",
      label: "SiliconFlow",
      base_url: "https://api.siliconflow.cn/v1",
      requires_api_key: true,
    },
    {
      value: "custom",
      label: "Custom",
      base_url: "",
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

function applyEdit(current: Catalog, edit: RegistryEdit): Catalog {
  const next = structuredClone(current);
  if (edit.kind === "provider" && !edit.delete && edit.ref?.connection_id) {
    const id = edit.ref.connection_id;
    const found = next.connections?.find((item) => item.id === id);
    if (found) Object.assign(found, edit.fields);
    else {
      (next.connections ??= []).push({
        id,
        ...(edit.fields as Record<string, unknown>),
      } as NonNullable<Catalog["connections"]>[number]);
    }
    return next;
  }
  stageRegistryAction(next, edit);
  return next;
}

function Harness({ startCatalog = initialCatalog() }: { startCatalog?: Catalog }) {
  const [catalog, setCatalog] = useState<Catalog>(startCatalog);
  // eslint-disable-next-line react-hooks/immutability
  mocks.settings = {
    catalog,
    draft: catalog,
    providers: PROVIDERS,
    connectionTargets: TARGETS,
    catalogEditable: true,
    settingsLoading: false,
    applying: false,
    focusModel: null,
    clearFocusModel: vi.fn(),
    reloadSettings: vi.fn(),
    applyCatalog: vi.fn(async () => true),
    mutateCatalog: (fn: (draft: Catalog) => void) => {
      setCatalog((cur) => {
        const copy = structuredClone(cur);
        fn(copy);
        return copy;
      });
    },
    saveRegistry: async (edit: RegistryEdit) => {
      mocks.saves.push(edit);
      setCatalog((cur) => applyEdit(cur, edit));
      return true;
    },
  } as unknown as SettingsContextValue;

  return <LanguageModelWorkspace />;
}

beforeEach(() => {
  mocks.fetch.mockReset();
  mocks.saves = [];
  window.history.replaceState(null, "", "/settings/llm");
  mocks.fetch.mockImplementation(async (url: string) => {
    if (url === "/api/settings/tests/llm/start") {
      return {
        ok: true,
        status: 200,
        json: async () => ({ run_id: "llm-test-123" }),
      };
    }
    if (url === "/api/settings/tests/llm/llm-test-123/events") {
      const encoder = new TextEncoder();
      const body = new ReadableStream({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              'data: {"type":"response","message":"OK","snippet":"OK"}\n\n' +
                'data: {"type":"completed","message":"LLM test completed successfully."}\n\n',
            ),
          );
          controller.close();
        },
      });
      return { ok: true, status: 200, body };
    }
    if (url === "/api/settings/model-capabilities") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          defaults: {
            tools: true,
            vision: false,
            json_output: true,
            context_window: 1000000,
          },
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "connected",
        models: [{ id: "Qwen/Qwen3-VL-32B", services: ["llm"], context_window: 131072 }],
      }),
    };
  });
});

it("renders defaults, provider-grouped AI services, and vendor accounts on one page", () => {
  render(<Harness />);
  expect(screen.getByText("modelHub.defaultsSection")).toBeVisible();
  expect(screen.getByText("modelHub.aiServicesTitle")).toBeVisible();
  expect(screen.getByText("modelHub.vendorAccountsTitle")).toBeVisible();
  expect(screen.getByText(/2 configured models/)).toBeVisible();
  expect(screen.getAllByText(/deepseek-flash/)[0]).toBeVisible();
  expect(screen.getByText(/deepseek-reasoner/)).toBeVisible();
});

it("switches the default chat model through the custom anchored menu select", async () => {
  render(<Harness />);
  const trigger = screen.getByRole("button", { name: "Default model" });
  expect(screen.getAllByText(/deepseek-flash/)[0]).toBeVisible();
  fireEvent.click(trigger);

  const listbox = screen.getByRole("listbox", { name: "Default model" });
  fireEvent.click(
    within(listbox).getByRole("option", { name: /deepseek-reasoner/ }),
  );

  await waitFor(() =>
    expect(mocks.saves).toContainEqual({
      kind: "default",
      service: "llm",
      profile_id: "p-deepseek",
      model_id: "m-reasoner",
    }),
  );
});

it("adds a new AI service via the two-pane workbench and persists per-model vision capability", async () => {
  render(<Harness />);
  fireEvent.click(
    screen.getByRole("button", { name: "modelHub.addServiceButton" }),
  );

  const dialog = screen.getByRole("dialog");
  const chooserGroup = within(dialog).getByRole("group", {
    name: "Provider type",
  });
  const tileButtons = within(chooserGroup).getAllByRole("button");
  expect(tileButtons[0]).toHaveTextContent("modelHub.customEndpointTitle");
  expect(
    within(dialog).queryByRole("button", {
      name: /settings\.providerServices\.others/,
    }),
  ).toBeNull();

  fireEvent.click(
    within(dialog).getByRole("button", { name: /SiliconFlow|硅基流动/ }),
  );

  // Progressive disclosure: known vendor asks for API key directly
  fireEvent.change(within(dialog).getByLabelText("API key"), {
    target: { value: "sk-sf-12345" },
  });

  // Add a custom vision model in the left pane and toggle Image input in the right pane
  fireEvent.change(
    within(dialog).getByLabelText("modelHub.customModelPlaceholder"),
    { target: { value: "my-private-vl" } },
  );
  fireEvent.click(within(dialog).getByRole("button", { name: "Add" }));

  const imageCheck = await within(dialog).findByRole("checkbox", {
    name: "Image input",
  });
  const ctxTrigger = within(dialog).getByRole("button", {
    name: "Context window",
  });
  await waitFor(() => expect(ctxTrigger).toHaveTextContent("1M"));

  // Switching context window via the preset dropdown updates immediately without an "Auto" option
  fireEvent.click(ctxTrigger);
  const ctxListbox = screen.getByRole("listbox", { name: "Context window" });
  expect(within(ctxListbox).queryByRole("option", { name: /Auto/ })).toBeNull();
  fireEvent.click(within(ctxListbox).getByRole("option", { name: "128K" }));
  expect(ctxTrigger).toHaveTextContent("128K");

  fireEvent.click(imageCheck);
  expect(imageCheck).toBeChecked();

  fireEvent.click(
    within(dialog).getByRole("button", { name: "modelHub.addAndSaveService" }),
  );

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const modelEdit = mocks.saves.find(
    (s) => s.kind === "model" && s.service === "llm" && !s.delete,
  );
  expect(modelEdit?.models).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        model: "my-private-vl",
        capabilities: expect.objectContaining({ vision: true }),
      }),
    ]),
  );
});

it("runs a real LLM connection test and toggles provider enabled state", async () => {
  render(<Harness />);

  // 1. Click Test provider connection on the row
  fireEvent.click(
    screen.getByRole("button", { name: /Test provider connection/ }),
  );
  expect(
    await screen.findByText(/modelHub\.testModelOk/),
  ).toBeVisible();

  // 2. Toggle the provider switch off, then back on
  const toggle = screen.getByRole("switch", {
    name: /modelHub\.toggleProvider/,
  });
  expect(toggle).toHaveAttribute("aria-checked", "true");
  fireEvent.click(toggle);

  await waitFor(() =>
    expect(mocks.saves).toContainEqual({
      kind: "provider",
      ref: { connection_id: "conn-deepseek" },
      fields: { enabled: false },
    }),
  );
  expect(toggle).toHaveAttribute("aria-checked", "false");
  expect(screen.getByText("modelHub.disabledBadge")).toBeVisible();
});

it("tests a disabled provider in isolation without targeting another enabled provider", async () => {
  const start = initialCatalog();
  start.connections = [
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
      provider: "deepseek",
      api_key: "***",
      base_url: "https://api.deepseek.com/v1",
      api_version: "",
      enabled: true,
    },
  ];
  start.services.llm = {
    active_profile_id: "p-b",
    active_model_id: "m-b",
    profiles: [
      {
        id: "p-a",
        name: "Disabled A",
        binding: "custom",
        provider_ref: { connection_id: "conn-a", binding: "custom" },
        api_key: "***",
        base_url: "https://a.example.test/v1",
        api_version: "",
        models: [
          {
            id: "m-a",
            name: "model-a",
            model: "model-a",
            context_window: "64000",
            context_window_source: "manual",
          },
        ],
      },
      {
        id: "p-b",
        name: "Enabled B",
        binding: "deepseek",
        provider_ref: { connection_id: "conn-b", binding: "deepseek" },
        api_key: "***",
        base_url: "https://api.deepseek.com/v1",
        api_version: "",
        models: [{ id: "m-b", name: "deepseek-chat", model: "deepseek-chat" }],
      },
    ],
  };

  render(<Harness startCatalog={start} />);

  fireEvent.click(
    screen.getByRole("button", {
      name: /Test provider connection · Disabled A/,
    }),
  );

  expect(await screen.findByText(/modelHub\.testModelOk/)).toBeVisible();
  const startCall = mocks.fetch.mock.calls.find(
    ([url]) => url === "/api/settings/tests/llm/start",
  )!;
  const payload = JSON.parse(String(startCall[1].body)) as { catalog: Catalog };
  expect(payload.catalog.connections).toHaveLength(1);
  expect(payload.catalog.connections?.[0].id).toBe("conn-a");
  expect(payload.catalog.services.llm.profiles).toHaveLength(1);
  expect(payload.catalog.services.llm.profiles[0]).toMatchObject({
    read_only: true,
    connection_id: "conn-a",
  });
  expect(payload.catalog.services.llm.profiles[0].models).toEqual([
    expect.objectContaining({ model: "model-a" }),
  ]);
});

