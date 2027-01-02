import React, { useState } from "react";
import {
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";
import type {
  Catalog,
  SettingsContextValue,
} from "@/features/settings/store/SettingsStore";
import { ModelsWorkspace } from "@/components/settings/ModelsWorkspace";
import { RegistryProbe } from "@/components/settings/RegistryControls";
import {
  flattenModels,
  providerRegistry,
  providerProbeInput,
  reconcileRegistrySave,
  providerServiceSupport,
  updateProvider,
} from "@/lib/provider-registry";
import { ProviderPicker } from "@/components/settings/ProviderPicker";
import { providerCatalog, type ProviderCatalogOption } from "@/lib/provider-catalog";
import { modelTestFingerprint } from "@/lib/model-settings";

const mocks = vi.hoisted(() => ({
  settings: {} as SettingsContextValue,
  fetch: vi.fn(),
  save: vi.fn(),
}));
vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => mocks.settings,
}));
vi.mock("@/lib/api", () => ({
  apiUrl: (s: string) => s,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (s: string, args?: Record<string, unknown>) =>
      s.replace(/{{(\w+)}}/g, (_, name) => String(args?.[name] ?? name)),
  }),
}));
// The embedding editor mounts the knowledge-base usage panel, which fetches.
vi.mock("@/features/knowledge/api/engines", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getEmbeddingUsage: () => Promise.resolve([]),
}));
vi.mock("@/components/settings/CodexOAuthCard", () => ({
  CodexOAuthCard: () => <div>Codex sign-in</div>,
}));
vi.mock("@/components/settings/CodeBuddyAuthCard", () => ({
  CodeBuddyAuthCard: () => <div>CodeBuddy sign-in</div>,
}));
function fixture(): Catalog {
  const services = Object.fromEntries(
    [
      "llm",
      "task",
      "embedding",
      "search",
      "tts",
      "stt",
      "imagegen",
      "videogen",
    ].map((s) => [
      s,
      { active_profile_id: null, active_model_id: null, profiles: [] },
    ]),
  ) as unknown as Catalog["services"];
  services.llm = {
    active_profile_id: "legacy",
    active_model_id: "one",
    profiles: [
      {
        id: "legacy",
        name: "My account",
        binding: "custom",
        api_key: "***",
        base_url: "https://example.test/v1",
        api_version: "",
        models: [
          {
            id: "one",
            name: "One",
            model: "model-one",
            context_window: "64000",
          },
          {
            id: "two",
            name: "Two",
            model: "model-two",
            context_window: "128000",
          },
        ],
      },
    ],
  };
  services.search = {
    active_profile_id: "search",
    profiles: [
      {
        id: "search",
        name: "Search account",
        provider: "tavily",
        api_key: "***",
        base_url: "",
        api_version: "",
        models: [],
      },
    ],
  };
  return { version: 1, connections: [], services };
}
/** A vendor no service table vouches for, on a connection shared across pages. */
const xai = () => ({
  id: "x",
  name: "xAI",
  provider: "xai",
  api_key: "***",
  base_url: "https://api.x.ai/v1",
  api_version: "",
});
let live: Catalog;
const minimaxProviders: Partial<SettingsContextValue["providers"]> = {
  llm: [
    { value: "custom", label: "Custom", base_url: "" },
    { value: "custom_anthropic", label: "Custom (Anthropic API)", status: "legacy", api_formats: ["anthropic"], default_api_format: "anthropic" },
    {
      value: "minimax", label: "MiniMax", status: "supported",
      base_url: "https://api.minimax.io/v1",
      api_formats: ["auto", "openai_chat", "openai_responses", "anthropic"],
      default_api_format: "auto",
      base_urls: { auto: "https://api.minimax.io/v1", openai_chat: "https://api.minimax.io/v1", anthropic: "https://api.minimax.io/anthropic" },
    },
    {
      value: "minimax_anthropic", label: "MiniMax (Anthropic)", status: "legacy",
      base_url: "https://api.minimax.io/anthropic",
      api_formats: ["anthropic"], default_api_format: "anthropic",
    },
  ],
  tts: [{ value: "minimax", label: "MiniMax", base_url: "https://api.minimax.io/v1" }],
};
function Harness({
  page,
  providerOptions,
}: {
  page: "llm" | "embedding" | "search" | "multimodal" | "voice";
  providerOptions?: Partial<SettingsContextValue["providers"]>;
}) {
  const [draft, setDraft] = useState(() => structuredClone(live));
  // The mocked `useSettings` has to see this render's draft, so the harness
  // publishes it on the way through rather than from an effect — by then the
  // component under test has already read the previous value.
  // eslint-disable-next-line react-hooks/immutability
  mocks.settings = {
    catalog: live,
    draft,
    catalogEditable: true,
    applying: false,
    modelTests: {},
    testRunning: null,
    providers: {
      llm: [{ value: "custom", label: "Custom", base_url: "" }],
      task: [],
      embedding: [],
      search: [{ value: "tavily", label: "Tavily", requires_api_key: true, requires_base_url: false }],
      tts: [],
      stt: [],
      imagegen: [],
      videogen: [],
      ...providerOptions,
    },
    connectionTargets: [],
    mutateCatalog: (change: (c: Catalog) => void) =>
      setDraft((current) => {
        const next = structuredClone(current);
        change(next);
        return next;
      }),
    saveRegistry: mocks.save,
    runDetailedTest: vi.fn(),
  } as unknown as SettingsContextValue;
  return <ModelsWorkspace page={page} />;
}
const vendors = () => screen.getByRole("group", { name: "Provider type" });
const pickVendor = (name: string | RegExp) =>
  fireEvent.click(within(vendors()).getByRole("button", { name }));
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const answers = (payload: unknown) =>
  mocks.fetch.mockResolvedValue({ ok: true, json: async () => payload });
const probed = (call = 0) => JSON.parse(mocks.fetch.mock.calls[call][1].body);
const typeModel = (id: string) => {
  fireEvent.change(screen.getByLabelText("settings.modelChoice.manual"), { target: { value: id } });
  press("Add");
};
beforeEach(() => {
  live = fixture();
  mocks.fetch.mockReset();
  mocks.save.mockReset();
  window.history.replaceState(null, "", "/settings/llm");
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
});

it("offers one MiniMax vendor with protocol choices instead of legacy provider aliases", () => {
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press("Add model");
  fireEvent.change(screen.getByRole("searchbox", { name: "settings.providerServices.search" }), { target: { value: "MiniMax" } });
  expect(within(vendors()).getAllByRole("button")).toHaveLength(1);
  pickVendor(/MiniMax/);
  const protocol = screen.getByRole("combobox", { name: "settings.providerServices.protocol" });
  expect(within(protocol).getByRole("option", { name: "OpenAI Chat Completions" })).toBeTruthy();
  expect(within(protocol).getByRole("option", { name: "Anthropic Messages" })).toBeTruthy();
});

it("places ModelGo and Modelflare before SiliconFlow with relationship badges and tracked setup links", () => {
  render(
    <Harness
      page="llm"
      providerOptions={{
        llm: [
          { value: "another", label: "Another provider", base_url: "https://example.test/v1" },
          { value: "modelgo", label: "ModelGo", base_url: "https://api.modelgo.ai/v1", api_formats: ["auto", "openai_chat", "openai_responses", "anthropic"], default_api_format: "auto" },
          { value: "siliconflow", label: "SiliconFlow", base_url: "https://api.siliconflow.cn/v1" },
          { value: "modelflare", label: "Modelflare", base_url: "https://modelflare.dev/v1", api_formats: ["auto", "openai_chat", "openai_responses", "anthropic"], default_api_format: "auto" },
        ],
      }}
    />,
  );
  press("Add model");
  const [first, second, third] = within(vendors()).getAllByRole("button");
  expect(first.textContent).toContain("ModelGo");
  expect(within(first).getByText("Sponsor")).toBeTruthy();
  expect(second.textContent).toContain("Modelflare");
  expect(within(second).getByText("Sponsor")).toBeTruthy();
  expect(third.textContent).toContain("SiliconFlow");
  expect(within(third).getByText("Partner")).toBeTruthy();

  fireEvent.click(first);
  expect(screen.getByLabelText("Provider URL")).toHaveAttribute("placeholder", "https://api.modelgo.ai/v1");
  expect(screen.getByRole("link", { name: "ModelGo website" })).toHaveAttribute(
    "href",
    "https://modelgo.ai/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app01",
  );
  expect(screen.getByRole("link", { name: "Configuration documentation" })).toHaveAttribute(
    "href",
    "https://modelgo.ai/docs/quickstart/quickstart/?utm_source=deeptutor&utm_medium=sponsorship&utm_content=app&campaign_id=deeptutor&ad_group_id=app02",
  );
});

it("links Modelflare setup to its sponsor sign-up and documentation", () => {
  render(
    <Harness
      page="llm"
      providerOptions={{
        llm: [{ value: "modelflare", label: "Modelflare", base_url: "https://modelflare.dev/v1" }],
      }}
    />,
  );
  press("Add model");
  pickVendor(/Modelflare/);
  expect(screen.getByLabelText("Provider URL")).toHaveAttribute("placeholder", "https://modelflare.dev/v1");
  expect(screen.getByRole("link", { name: "Modelflare website" })).toHaveAttribute(
    "href",
    "https://modelflare.dev/sign-up?utm_source=github&utm_campaign=deeptutor",
  );
  expect(screen.getByRole("link", { name: "Configuration documentation" })).toHaveAttribute(
    "href",
    "https://docs.modelflare.dev/quickstart/?utm_source=github&utm_campaign=deeptutor",
  );
});

it("switches MiniMax default endpoints and probes with the chosen protocol while preserving custom URLs", async () => {
  answers({ status: "connected", models: [] });
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press("Add model");
  pickVendor(/MiniMax/);
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "test-key" } });
  const protocol = screen.getByLabelText("settings.providerServices.protocol");
  const url = screen.getByLabelText("Provider URL") as HTMLInputElement;
  fireEvent.change(protocol, { target: { value: "anthropic" } });
  expect(url.placeholder).toBe("https://api.minimax.io/anthropic");
  press("settings.modelConnection.detect");
  await waitFor(() => expect(screen.getByText(/settings.providerServices.catalogListed/)).toBeTruthy());
  expect(probed()).toMatchObject({ binding: "minimax", api_format: "anthropic", base_url: "https://api.minimax.io/anthropic" });
  fireEvent.change(url, { target: { value: "https://gateway.test/minimax" } });
  fireEvent.change(protocol, { target: { value: "openai_chat" } });
  expect(url.value).toBe("https://gateway.test/minimax");
  press("settings.modelConnection.detect");
  await waitFor(() => expect(mocks.fetch).toHaveBeenCalledTimes(2));
  expect(probed(1)).toMatchObject({ api_format: "openai_chat", base_url: "https://gateway.test/minimax" });
  // Let the second answer land inside this test.
  await screen.findByText(/settings.providerServices.catalogListed/);
});

it("keeps existing MiniMax Anthropic accounts and their models editable without changing identity", () => {
  Object.assign(live.services.llm.profiles[0], { binding: "minimax_anthropic", base_url: "", api_format: "anthropic" });
  const stored = structuredClone(live);
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press(/One.*My account/);
  expect((screen.getByLabelText("Provider URL") as HTMLInputElement).placeholder).toBe("https://api.minimax.io/anthropic");
  const protocol = screen.getByLabelText("settings.providerServices.protocol");
  expect(within(protocol).getAllByRole("option").map(o => o.textContent)).toEqual(["Anthropic Messages"]);
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "rotated" } });
  expect(mocks.settings.draft.services.llm.profiles[0]).toEqual({ ...stored.services.llm.profiles[0], api_key: "rotated" });
  expect(live).toEqual(stored);
});

it("projects old accounts and models without rewriting stored data or combining accounts", () => {
  const before = structuredClone(live);
  expect(providerRegistry(live).map((p) => p.id)).toEqual([
    "llm:legacy",
    "search:search",
  ]);
  expect(flattenModels(live, ["llm"]).map((r) => r.model?.id)).toEqual([
    "one",
    "two",
  ]);
  expect(live).toEqual(before);
});
it("keeps a flat model list, shows the selected identity, and masks the key it uses", () => {
  render(<Harness page="llm" />);
  fireEvent.click(screen.getByRole("button", { name: /Two.*My account/ }));
  const editor = screen.getByRole("region", { name: "Model settings" });
  expect(within(editor).getByRole("heading", { name: "Two" })).toBeTruthy();
  expect(within(editor).getByLabelText("Model ID")).toHaveValue("model-two");
  expect(within(editor).queryByLabelText("Context length (tokens)")).toBeNull();
  // Only the server's placeholder ever reaches the page.
  expect(within(editor).getByLabelText("API key")).toHaveAttribute("type", "password");
  expect(within(editor).getByLabelText("API key")).toHaveValue("***");
  expect(within(editor).getByText("settings.modelConnection.shared")).toBeTruthy();
  expect(mocks.settings.draft.services.llm.active_model_id).toBe("one");
  fireEvent.click(within(editor).getByRole("button", { name: "Rename model" }));
  fireEvent.change(
    within(editor).getByRole("textbox", { name: "Rename model" }),
    { target: { value: "My reasoning model" } },
  );
  fireEvent.blur(within(editor).getByLabelText("Rename model"));
  expect(
    within(editor).getByRole("heading", { name: "My reasoning model" }),
  ).toBeTruthy();
  expect(mocks.settings.draft.services.llm.profiles[0].models[1].id).toBe(
    "two",
  );
});
it("sets a model up from nothing: vendor, key, model", async () => {
  live.services.llm = { active_profile_id: null, active_model_id: null, profiles: [] };
  answers({ status: "connected", models: [
    { id: "chat-a", services: ["llm"], context_window: 65536 },
    { id: "embed", services: ["embedding"] },
  ] });
  // No account exists, and none is needed first.
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  pickVendor(/MiniMax/);
  press("settings.modelConnection.detect");
  expect(screen.getByRole("alert").textContent).toBe("quickSetup.connect.missingKey");
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "own-key" } });
  press("settings.modelConnection.detect");
  fireEvent.click(await screen.findByRole("checkbox", { name: "chat-a" }));
  expect(screen.queryByRole("checkbox", { name: "embed" })).toBeNull();
  press("Add selected models");
  const editor = screen.getByRole("region", { name: "Model settings" });
  expect(within(editor).getByRole("heading", { name: "chat-a" })).toBeTruthy();
  const { profiles, active_profile_id, active_model_id } = mocks.settings.draft.services.llm;
  expect(profiles).toHaveLength(1);
  expect(profiles[0]).toMatchObject({ binding: "minimax", api_key: "own-key", models: [{ model: "chat-a", context_window: "65536" }] });
  expect(profiles[0]).not.toHaveProperty("provider_ref");
  expect([active_profile_id, active_model_id]).toEqual([profiles[0].id, profiles[0].models[0].id]);
  expect(mocks.settings.draft.connections).toEqual([]);
  expect(mocks.save).not.toHaveBeenCalled();
});

it("takes a model ID by hand without a check, and names the model after it", () => {
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press("Add model");
  pickVendor(/MiniMax/);
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "own-key" } });
  press("settings.modelConnection.manual");
  expect(screen.getByRole("button", { name: "Add selected models" })).toBeDisabled();
  typeModel("custom/model-id");
  press("Add selected models");
  expect(mocks.fetch).not.toHaveBeenCalled();
  const profile = mocks.settings.draft.services.llm.profiles.at(-1)!;
  expect(profile.models[0]).toMatchObject({ model: "custom/model-id", name: "custom/model-id" });
  // Adding never takes over from the model in use.
  expect(mocks.settings.draft.services.llm.active_model_id).toBe("one");
});

it("restores the add panel from the URL so a refresh shows the same surface", () => {
  live.services.llm.profiles[0].discovery = { status: "connected", models: [] };
  window.history.replaceState(null, "", "/settings/llm?add=1&provider=llm%3Alegacy&model=typed-before");
  render(<Harness page="llm" />);
  const panel = screen.getByRole("region", { name: "Add model" });
  expect(within(panel).getByText("My account")).toBeTruthy();
  expect(within(panel).getByRole("checkbox", { name: "typed-before" })).toBeChecked();
  press("settings.modelConnection.change");
  expect(new URLSearchParams(window.location.search).has("provider")).toBe(false);
  expect(vendors()).toBeTruthy();
});

it("opens exactly the model named by profile and model query parameters", () => {
  window.history.replaceState(
    null,
    "",
    "/settings/llm?profile=legacy&model=two",
  );
  render(<Harness page="llm" />);
  const editor = screen.getByRole("region", { name: "Model settings" });
  expect(within(editor).getByRole("heading", { name: "Two" })).toBeTruthy();
  expect(within(editor).getByLabelText("Model ID")).toHaveValue("model-two");
});

it("marks a blank model ID in the editor and blocks making it the default", () => {
  window.history.replaceState(
    null,
    "",
    "/settings/llm?profile=legacy&model=two",
  );
  render(<Harness page="llm" />);
  const editor = screen.getByRole("region", { name: "Model settings" });
  fireEvent.change(within(editor).getByLabelText("Model ID"), {
    target: { value: "" },
  });
  expect(within(editor).getByRole("alert").textContent).toBe(
    "Model ID is required.",
  );
  expect(
    within(editor).getByRole("button", { name: "Set as default" }),
  ).toBeDisabled();
});
it("search is a flat engine configuration without a fake context or model ID", () => {
  render(<Harness page="search" />);
  fireEvent.click(
    screen.getByRole("button", { name: /Search account.*Search account/ }),
  );
  expect(screen.getByRole("region", { name: "settings.modelConnection.title" })).toBeVisible();
  // How many results a search returns is one choice, on the model configuration page.
  expect(screen.queryByRole("spinbutton")).toBeNull();
  expect(screen.queryByLabelText("Model ID")).toBeNull();
  expect(screen.queryByLabelText("Context length (tokens)")).toBeNull();
});
it("names the engine behind a search account whose own name hides it", () => {
  live.services.search.profiles[0].name = "Default Search Provider";
  render(<Harness page="search" />);
  fireEvent.click(screen.getByRole("button", { name: /Default Search Provider · Tavily/ }));
  const editor = screen.getByRole("region", { name: "Model settings" });
  expect(within(editor).getByText("Default Search Provider · Tavily")).toBeTruthy();
});
it("only offers search engines with a supported adapter", () => {
  live.connections = [xai()];
  render(<Harness page="search" />);
  press("Add search configuration");
  expect(screen.queryByRole("button", { name: "xAI" })).toBeNull();
  expect(screen.getByRole("button", { name: "Search account" })).toBeTruthy();
  expect(within(vendors()).getAllByRole("button").map((b) => b.textContent)).toEqual([expect.stringContaining("Tavily")]);
});
it("sets up a search engine with a key of its own and leaves the one in use alone", () => {
  render(<Harness page="search" />);
  press("Add search configuration");
  pickVendor(/Tavily/);
  const panel = screen.getByRole("region", { name: "Add search configuration" });
  fireEvent.change(within(panel).getByLabelText("API key"), { target: { value: "tvly" } });
  fireEvent.click(within(panel).getByRole("button", { name: "Add search configuration" }));
  const bucket = mocks.settings.draft.services.search;
  expect(bucket.profiles.at(-1)).toMatchObject({ provider: "tavily", api_key: "tvly", display_name: "Tavily", models: [] });
  expect(bucket.active_profile_id).toBe("search");
});

const shared = () => {
  live.connections = [{ ...xai(), provider: "minimax", name: "Shared", base_url: "https://gateway.test/v1" }];
  live.services.llm.profiles[0].models[0].provider_ref = { connection_id: "x", binding: "minimax" };
};
it("shows a shared account without its key and lets one model go its own way", () => {
  shared();
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press(/One.*Shared/);
  expect(screen.queryByLabelText("API key")).toBeNull();
  expect(screen.getByRole("link", { name: "settings.modelConnection.editShared" })).toHaveAttribute(
    "href", "/settings/quick-setup?provider=connection%3Ax",
  );
  press("settings.modelConnection.separate");
  const { profiles } = mocks.settings.draft.services.llm;
  const own = profiles.at(-1)!;
  // The server fills the placeholder in from where it came.
  expect(own).toMatchObject({ provider_only: true, binding: "minimax", api_key: "***", base_url: "https://gateway.test/v1", credentials_from: { connection_id: "x" }, models: [] });
  // Knowledge bases and chats point at these IDs, so they must not move.
  expect(profiles[0].models.map((m) => m.id)).toEqual(["one", "two"]);
  expect(profiles[0].models[0].provider_ref).toMatchObject({ service: "llm", profile_id: own.id });
  fireEvent.change(screen.getByLabelText("API key"), { target: { value: "mine" } });
  expect(mocks.settings.draft.services.llm.profiles.at(-1)!.api_key).toBe("mine");
  expect(mocks.settings.draft.connections![0].api_key).toBe("***");
});
it("switches one model to another vendor with a blank key, and back to a saved account", () => {
  live.connections = [{ ...xai(), provider: "minimax", name: "Shared" }];
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press(/Two.*My account/);
  press("settings.modelConnection.change");
  pickVendor(/MiniMax/);
  const llm = () => mocks.settings.draft.services.llm;
  expect(llm().profiles[0]).toMatchObject({ binding: "custom", api_key: "***" });
  expect(llm().profiles.at(-1)).toMatchObject({ provider_only: true, binding: "minimax", api_key: "" });
  expect(screen.getByLabelText("API key")).toHaveValue("");
  press("settings.modelConnection.change");
  press("Shared");
  // The key it had to itself goes with it.
  expect(llm().profiles.map((p) => p.id)).toEqual(["legacy"]);
  expect(llm().profiles[0].models[1].provider_ref).toMatchObject({ connection_id: "x" });
});
it("drops a private key with its model but keeps saved accounts", () => {
  shared();
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press(/One.*Shared/);
  press("settings.modelConnection.separate");
  expect(mocks.settings.draft.services.llm.profiles).toHaveLength(2);
  press("Remove model");
  expect(mocks.settings.draft.services.llm.profiles.map((p) => p.id)).toEqual(["legacy"]);
  expect(mocks.settings.draft.connections).toHaveLength(1);
});
it("invalidates tests on referenced key changes but keeps them after unrelated model edits", () => {
  const model = live.services.llm.profiles[0].models[0];
  model.provider_ref = {
    service: "search",
    profile_id: "search",
    binding: "custom",
  };
  const before = modelTestFingerprint(live, "llm", "legacy", "one");
  live.services.llm.profiles[0].models[1].model = "changed-sibling";
  expect(modelTestFingerprint(live, "llm", "legacy", "one")).toBe(before);
  live.services.search.profiles[0].api_key = "rotated";
  expect(modelTestFingerprint(live, "llm", "legacy", "one")).not.toBe(before);
});
it("reconciles a single model save without overwriting sibling or later typing", () => {
  const submitted = structuredClone(live),
    current = structuredClone(live),
    saved = structuredClone(live);
  current.services.llm.profiles[0].models[1].model = "unsaved-sibling";
  saved.services.llm.profiles[0].models[0].name = "Saved name";
  const edit = {
    kind: "model" as const,
    service: "llm" as const,
    profile_id: "legacy",
    model: submitted.services.llm.profiles[0].models[0],
  };
  const next = reconcileRegistrySave(current, submitted, saved, edit);
  expect(next.services.llm.profiles[0].models[1].model).toBe("unsaved-sibling");
  expect(next.services.llm.profiles[0].models[0].name).toBe("Saved name");
  current.services.llm.profiles[0].models[0].name = "Typed during save";
  expect(
    reconcileRegistrySave(current, submitted, saved, edit).services.llm
      .profiles[0].models[0].name,
  ).toBe("Typed during save");
});
it("discards an in-flight discovery after switching provider credentials", async () => {
  let finish!: (v: unknown) => void;
  mocks.fetch.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const onResult = vi.fn();
  const view = render(
    <RegistryProbe
      input={{
        service: "llm",
        binding: "custom",
        base_url: "https://old.test",
        api_key: "old",
      }}
      onResult={onResult}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Get model list" }));
  view.rerender(
    <RegistryProbe
      input={{
        service: "llm",
        binding: "custom",
        base_url: "https://new.test",
        api_key: "new",
      }}
      onResult={onResult}
    />,
  );
  finish({
    ok: true,
    json: async () => ({ status: "connected", models: [{ id: "stale" }] }),
  });
  await waitFor(() =>
    expect(mocks.fetch.mock.calls[0][1].signal.aborted).toBe(true),
  );
  expect(onResult).not.toHaveBeenCalled();
});


it("sends the search proxy and explains JSON rejection from a Docker loopback address", async () => {
  const catalog = fixture();
  catalog.services.search.profiles = [{
    id: "search", name: "Local search", provider: "searxng",
    base_url: "http://localhost:8888", api_key: "", api_version: "",
    proxy: "http://proxy:3128", models: [],
  }];
  const source = providerRegistry(catalog).find(item => item.provider === "searxng")!;
  mocks.fetch.mockResolvedValue({
    ok: true,
    json: async () => ({ status: "json_forbidden", models: [], http_status: 403 }),
  });
  render(<RegistryProbe input={providerProbeInput(source)} onResult={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Get model list" }));
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("search.formats"));
  expect(screen.getByRole("status").textContent).toContain("HTTP 403");
  expect(screen.getByRole("status").textContent).toContain("DeepTutor container");
  expect(JSON.parse(mocks.fetch.mock.calls[0][1].body).proxy).toBe("http://proxy:3128");
});

it("shows an empty search result as a reachable API with an engine warning", () => {
  render(<RegistryProbe
    input={{ service: "search", binding: "searxng", base_url: "http://localhost:8888" }}
    discovery={{ status: "connected", models: [], warning: "empty_results" }}
    onResult={() => {}}
  />);
  expect(screen.getByRole("status").textContent).toContain("Provider connected");
  expect(screen.getByRole("status").textContent).toContain("enabled engines");
  expect(screen.getByRole("status").textContent).not.toContain("DeepTutor container");
});

it.each([
  ["voice", ["tts", "stt"], ["imagegen", "videogen"], "Text-to-Speech", "Speech-to-Text"],
  ["multimodal", ["imagegen", "videogen"], ["tts", "stt"], "Image Generation", "Video Generation"],
] as const)("%s only lists and creates its own model types", (page, included, excluded, first, second) => {
  for (const service of ["tts", "stt", "imagegen", "videogen"] as const) {
    live.services[service].profiles = [{
      ...structuredClone(live.services.llm.profiles[0]),
      id: service,
      models: [{ id: service, model: `${service}-model`, name: `${service}-model` }],
    }];
  }
  render(<Harness page={page} />);
  for (const service of included) expect(screen.getAllByText(`${service}-model`).length).toBeGreaterThan(0);
  for (const service of excluded) expect(screen.queryByText(`${service}-model`)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Add model" }));
  const select = screen.getByRole("combobox", { name: "Model type" });
  expect(within(select).getAllByRole("option").map(option => option.textContent)).toEqual([first, second]);
  expect((select as HTMLSelectElement).value).toBe(included[0]);
});


it("adds a model over plain HTTP, where crypto.randomUUID does not exist", () => {
  // `crypto.randomUUID` is secure-context-only, so a deployment reached over
  // plain HTTP (a LAN box, a VPS without TLS) has none. Minting the ID used to
  // throw inside the click handler, so the button did nothing at all.
  const webCrypto = globalThis.crypto as {
    randomUUID?: typeof globalThis.crypto.randomUUID;
  };
  const original = webCrypto?.randomUUID;
  if (webCrypto) webCrypto.randomUUID = undefined;
  try {
    render(<Harness page="llm" />);
    press("Add model");
    pickVendor(/Custom/);
    fireEvent.change(screen.getByLabelText("settings.providerServices.name"), { target: { value: "My gateway" } });
    fireEvent.change(screen.getByLabelText("Provider URL"), { target: { value: "http://gateway.test/v1" } });
    press("settings.modelConnection.manual");
    typeModel("local-model");
    press("Add selected models");
    const added = mocks.settings.draft.services.llm.profiles.at(-1)!;
    expect(added).toMatchObject({ binding: "custom", api_key: "", name: "My gateway", base_url: "http://gateway.test/v1", api_format: "auto" });
    expect(added.id).toMatch(/^llm-profile-[0-9a-f-]{36}$/);
  } finally {
    if (webCrypto) webCrypto.randomUUID = original;
  }
});

it("offers a saved account for a service its owner switched on, with the chosen adapter", () => {
  Object.assign(live.services.llm.profiles[0], {
    service_overrides: { tts: { enabled: true, binding: "custom" }, stt: { enabled: false } },
    discovery: { status: "connected", models: [] },
  });
  render(<Harness page="voice" />);
  press("My account");
  typeModel("speech-1");
  press("Add selected models");
  expect(mocks.settings.draft.services.tts.profiles.at(-1)?.provider_ref).toMatchObject({ service: "llm", profile_id: "legacy", binding: "custom" });
  press("Add model");
  fireEvent.change(screen.getByLabelText("Model type"), { target: { value: "stt" } });
  expect(screen.queryByRole("button", { name: "My account" })).toBeNull();
});

it("uses live service metadata while manual choices survive reprobes and credential edits", () => {
  const source = providerRegistry(live)[0];
  source.source.discovery = { status: "connected", models: [], capabilities: [{ category: "tts", evidence: "metadata" }] };
  const providers = { llm: [], tts: [] } as unknown as SettingsContextValue["providers"];
  expect(providerServiceSupport(source, "tts", [], providers)).toEqual({ enabled: true, evidence: "detected" });
  updateProvider(live, source.ref, "service_overrides", { tts: { enabled: false }, stt: { enabled: true, binding: "custom" } });
  expect(source.source.discovery?.status).toBe("connected");
  expect(providerServiceSupport(source, "tts", [], providers)).toEqual({ enabled: false, evidence: "manual" });
  updateProvider(live, source.ref, "api_key", "rotated");
  expect(source.source.discovery).toBeUndefined();
  expect(providerServiceSupport(source, "stt", [], providers)).toEqual({ enabled: true, evidence: "manual" });
});

const vendor = (value: string, label: string, services: ProviderCatalogOption["services"]): ProviderCatalogOption => ({ value, label, service: services[0] ?? "llm", services });

it("categorizes cross-service providers without duplicating accounts and supports search", () => {
  render(<ProviderPicker filterable onPick={vi.fn()} options={[
    vendor("a", "Aggregate", ["llm", "tts"]),
    vendor("b", "Search only", ["search"]),
    vendor("custom", "Custom", []),
  ]} />);
  const filter = screen.getByRole("combobox", { name: "settings.providerServices.filter" });
  fireEvent.change(filter, { target: { value: "multi" } });
  expect(within(vendors()).getAllByRole("button")).toHaveLength(1);
  expect(within(vendors()).getByRole("button", { name: /Aggregate/ })).toBeTruthy();
  fireEvent.change(filter, { target: { value: "all" } });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Search only" } });
  expect(within(vendors()).getAllByRole("button")).toHaveLength(1);
});

it("lists every vendor once, and only those that serve a page's own service", () => {
  const providers = {
    llm: [{ value: "dashscope", label: "DashScope" }, { value: "old", label: "Old", status: "legacy" }],
    embedding: [{ value: "aliyun", label: "Aliyun" }, { value: "jina", label: "Jina" }],
    search: [{ value: "bocha", label: "Bocha" }, { value: "none", label: "None" }, { value: "baidu", label: "Baidu", status: "deprecated" }],
  } as unknown as SettingsContextValue["providers"];
  const targets = [{ provider: "dashscope", label: "DashScope", services: { embedding: { provider: "aliyun" } } }] as unknown as SettingsContextValue["connectionTargets"];
  const names = (service?: "llm" | "embedding" | "search") =>
    providerCatalog(providers, targets, "en", service).map((option) => option.value).sort();
  // Aliyun embeddings are DashScope under another name, so the full list has one.
  expect(names()).toEqual(["bocha", "dashscope", "jina"]);
  expect(names("embedding")).toEqual(["aliyun", "jina"]);
  expect(names("search")).toEqual(["bocha"]);
  expect(names("llm")).toEqual(["dashscope"]);
});

it("failed reprobes replace stale discovery instead of retaining a green capability result", async () => {
  mocks.fetch.mockRejectedValue(new Error("network"));
  const onResult = vi.fn();
  render(<RegistryProbe input={{ service: "llm", binding: "custom", base_url: "https://gateway.test/v1" }} discovery={{ status: "connected", models: [{ id: "old" }] }} onResult={onResult} />);
  fireEvent.click(screen.getByRole("button", { name: "Get model list" }));
  await waitFor(() => expect(onResult).toHaveBeenCalledWith(expect.objectContaining({ status: "unreachable", models: [] })));
  expect(screen.queryByText("settings.providerServices.catalogListed")).toBeNull();
});


it("keeps what is being added when the catalog gains another model", () => {
  live.services.llm.profiles[0].discovery = { status: "connected", models: [] };
  window.history.replaceState(null, "", "/settings/llm?add=1&service=llm&provider=llm%3Alegacy");
  render(<Harness page="llm" />);
  typeModel("custom-unsaved");
  act(() => mocks.settings.mutateCatalog((next) => {
    next.services.llm.profiles[0].models.push({ id: "arrived", name: "Arrived", model: "arrived" });
  }));
  expect(screen.getByRole("checkbox", { name: "custom-unsaved" })).toBeChecked();
});

it("imports filtered models once into the draft while preserving existing models and defaults", () => {
  live.services.llm.profiles[0].discovery = { status: "connected", models: [
    { id: "model-one", services: ["llm"] },
    { id: "chat-a", services: ["llm"] },
    { id: "chat-a", services: ["llm"] },
    { id: "chat-b", services: ["llm"] },
    { id: "unknown" },
    { id: "embed-only", services: ["embedding"] },
  ] };
  const before = structuredClone(live);
  render(<Harness page="llm" />);
  press("Add model");
  press("My account");
  expect(screen.getByRole("checkbox", { name: /model-one/ })).toBeDisabled();
  expect(screen.queryByRole("checkbox", { name: "embed-only" })).toBeNull();
  // A model of unknown kind is offered apart and never swept up in bulk.
  expect(screen.queryByRole("checkbox", { name: "unknown" })).toBeNull();
  press("settings.modelImport.selectFiltered");
  expect(screen.getByRole("status").textContent).toBe("settings.modelImport.selected");
  press("settings.modelChoice.showUnsorted");
  expect(screen.getByRole("checkbox", { name: "unknown" })).not.toBeChecked();
  fireEvent.click(screen.getByRole("checkbox", { name: "unknown" }));
  fireEvent.click(screen.getByRole("button", { name: "Add selected models" }));
  const bucket = mocks.settings.draft.services.llm;
  expect(bucket.profiles.flatMap(p => p.models).map(m => m.model)).toEqual(["model-one", "model-two", "chat-a", "chat-b", "unknown"]);
  expect(bucket.active_profile_id).toBe("legacy");
  expect(bucket.active_model_id).toBe("one");
  // Models of one account share its profile, next to the untouched ones.
  expect(bucket.profiles).toHaveLength(1);
  expect(bucket.profiles[0].models.slice(0, 2)).toEqual(before.services.llm.profiles[0].models);
  expect(bucket.profiles[0].models.slice(2).every(m => m.provider_ref?.profile_id === "legacy")).toBe(true);
  expect(live).toEqual(before);
  expect(mocks.save).not.toHaveBeenCalled();
});

it("lists with the provider's protocol-specific endpoint and keeps manual entry available on failure", async () => {
  live.connections = [{ id: "minimax", name: "MiniMax", provider: "minimax", source_service: "llm", api_key: "***", base_url: "", api_version: "", api_format: "anthropic" }];
  answers({ status: "unavailable", models: [] });
  render(<Harness page="llm" providerOptions={minimaxProviders} />);
  press("Add model");
  press("MiniMax");
  // An account never listed before is listed right away, and only once.
  await screen.findByText(/This provider does not expose a model list/);
  expect(mocks.fetch).toHaveBeenCalledTimes(1);
  expect(probed()).toMatchObject({ api_format: "anthropic", base_url: "https://api.minimax.io/anthropic", connection_id: "minimax" });
  typeModel("manual-model");
  press("Add selected models");
  expect(mocks.settings.draft.services.llm.profiles.at(-1)?.models[0].model).toBe("manual-model");
});

it("discards a pending model list when switching providers", async () => {
  let finish!: (v: unknown) => void;
  mocks.fetch.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  render(<Harness page="llm" />);
  press("Add model");
  press("My account");
  press("settings.modelConnection.change");
  await act(async () => finish({ ok: true, json: async () => ({ status: "connected", models: [{ id: "stale" }] }) }));
  expect(mocks.fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(mocks.settings.draft.services.llm.profiles[0].discovery).toBeUndefined();
});

it.each([
  ["voice", "tts", "stt"],
  ["multimodal", "imagegen", "videogen"],
] as const)("resets the selection when switching %s service types", (page, first, second) => {
  live.connections = [{ ...xai(), service_overrides: { [first]: { enabled: true }, [second]: { enabled: true } }, discovery: { status: "connected", models: [{ id: "shared", services: [first, second] }, { id: "first-only", services: [first] }] } }];
  render(<Harness page={page} />);
  press("xAI");
  fireEvent.click(screen.getByRole("checkbox", { name: "shared" }));
  fireEvent.change(screen.getByLabelText("Model type"), { target: { value: second } });
  press("xAI");
  expect(screen.getByRole("checkbox", { name: "shared" })).not.toBeChecked();
  expect(screen.queryByRole("checkbox", { name: "first-only" })).toBeNull();
  expect(screen.getByRole("button", { name: "Add selected models" })).toBeDisabled();
});

it("clears a selection and offers added models only as added the next time", async () => {
  answers({ status: "connected", models: [{ id: "new-a", services: ["llm"] }, { id: "new-b", services: ["llm"] }] });
  render(<Harness page="llm" />);
  press("Add model");
  press("My account");
  await screen.findByRole("checkbox", { name: "new-a" });
  press("settings.modelImport.selectFiltered");
  press("settings.modelImport.clear");
  expect(screen.getByRole("button", { name: "Add selected models" })).toBeDisabled();
  press("settings.modelImport.selectFiltered");
  press("Add selected models");
  press("Add model");
  press("My account");
  expect(screen.getByRole("checkbox", { name: /new-a/ })).toBeDisabled();
  expect(screen.getByRole("checkbox", { name: /new-b/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Add selected models" })).toBeDisabled();
  // The first list was kept, so it is not fetched again.
  expect(mocks.fetch).toHaveBeenCalledTimes(1);
});

it("adds embeddings through the existing service adapter and preserves task inheritance", async () => {
  live.services.task.mode = "inherit";
  live.connections = [{ ...xai(), service_overrides: { embedding: { enabled: true, binding: "custom" } }, discovery: { status: "connected", models: [{ id: "embed-a", services: ["embedding"] }, { id: "chat-only", services: ["llm"] }] } }];
  const task = structuredClone(live.services.task);
  render(<Harness page="embedding" />);
  press("xAI");
  expect(screen.queryByRole("checkbox", { name: "chat-only" })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "embed-a" }));
  press("Add selected models");
  expect(mocks.settings.draft.services.embedding.profiles[0].models[0]).toMatchObject({ model: "embed-a", provider_ref: { connection_id: "x", binding: "custom" } });
  expect(mocks.settings.draft.services.task).toEqual(task);
  await waitFor(() => expect(screen.queryByText("Loading...")).toBeNull());
});

it("does not retry a failed listing on its own but lets the user try again", async () => {
  answers({ status: "auth_error", models: [] });
  render(<Harness page="llm" />);
  press("Add model");
  press("My account");
  await screen.findByText(/The provider rejected these credentials/);
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)); });
  expect(mocks.fetch).toHaveBeenCalledTimes(1);
  press("quickSetup.model.refresh");
  await waitFor(() => expect(mocks.fetch).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole("button", { name: "quickSetup.model.refresh" })).toBeEnabled());
});

it("keeps small relays under Others, one click away", () => {
  const onPick = vi.fn();
  render(<ProviderPicker onPick={onPick} options={[
    vendor("openrouter", "OpenRouter", ["llm"]),
    vendor("sidehop", "Sidehop", ["llm"]),
    vendor("y_api", "Y-API", ["llm"]),
  ]} />);
  const has = (name: RegExp) => Boolean(within(vendors()).queryByRole("button", { name }));
  expect([has(/OpenRouter/), has(/Sidehop/), has(/Y-API/)]).toEqual([true, false, false]);

  press(/settings\.providerServices\.others/);
  expect([has(/OpenRouter/), has(/Sidehop/), has(/Y-API/)]).toEqual([false, true, true]);
  pickVendor(/Sidehop/);
  expect(onPick).toHaveBeenLastCalledWith(expect.objectContaining({ value: "sidehop" }));

  press("Back");
  expect(has(/OpenRouter/)).toBe(true);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "side" } });
  expect([has(/OpenRouter/), has(/Sidehop/)]).toEqual([false, true]);
});

it('stores multiple enabled reasoning levels instead of a fixed chat default', () => {
  live.services.llm.profiles[0].models[1].enabled_reasoning_efforts = [];
  render(<Harness page="llm" />)
  fireEvent.click(screen.getByRole('button', { name: /Two.*My account/ }))
  const editor = screen.getByRole('region', { name: 'Model settings' })
  fireEvent.click(within(editor).getByRole('checkbox', { name: 'Low' }))
  fireEvent.click(within(editor).getByRole('checkbox', { name: 'High' }))
  const model = mocks.settings.draft.services.llm.profiles[0].models[1]
  expect(model.enabled_reasoning_efforts).toEqual(['low', 'high'])
  expect(model.reasoning_effort).toBeUndefined()
})

it('allows switching the default from Auto for models without a built-in effort table', () => {
  live.services.llm.profiles[0].binding = 'openai'
  live.services.llm.profiles[0].models[1].model = 'unknown-model'
  live.services.llm.profiles[0].models[1].enabled_reasoning_efforts = ['low', 'high']
  render(<Harness page="llm" />)
  fireEvent.click(screen.getByRole('button', { name: /Two.*My account/ }))
  const editor = screen.getByRole('region', { name: 'Model settings' })
  fireEvent.click(within(editor).getByText('Other tasks: default reasoning'))
  const select = within(editor).getByRole('combobox', { name: 'Provider reasoning mode' })
  expect(select).toHaveValue('')
  expect(within(select).getByRole('option', { name: 'Provider default (Auto)' })).toBeTruthy()
  fireEvent.change(select, { target: { value: 'high' } })
  expect(select).toHaveValue('high')
  fireEvent.change(select, { target: { value: 'low' } })
  expect(select).toHaveValue('low')
  fireEvent.change(select, { target: { value: '' } })
  expect(select).toHaveValue('')
})

it("retains a provider's adaptive mode when enabling chat levels", () => {
  live.services.llm.profiles[0].models[1].reasoning_effort = "adaptive";
  render(<Harness page="llm" />);
  fireEvent.click(screen.getByRole("button", { name: /Two.*My account/ }));
  const editor = screen.getByRole("region", { name: "Model settings" });
  fireEvent.click(within(editor).getByText("Other tasks: default reasoning"));
  expect(within(editor).getByRole("combobox", { name: "Provider reasoning mode" })).toHaveValue("adaptive");
  fireEvent.click(within(editor).getByRole("checkbox", { name: "Low" }));
  expect(mocks.settings.draft.services.llm.profiles[0].models[1].reasoning_effort).toBe("adaptive");
});

it("uses the linked model's Responses connection instead of the profile protocol", () => {
  const profile = live.services.llm.profiles[0];
  profile.api_format = "openai_chat";
  live.connections = [{ ...xai(), provider: "custom", api_format: "openai_responses" }];
  Object.assign(profile.models[1], {model: "qwen3-test", provider_ref: {connection_id: "x"}});
  render(<Harness page="llm" />);
  fireEvent.click(screen.getByRole("button", { name: /Two.*xAI/ }));
  const editor = within(screen.getByRole("region", { name: "Model settings" }));
  expect(editor.getByRole("checkbox", { name: "Medium" })).toBeEnabled();
  expect(editor.getByRole("checkbox", { name: "None" })).toBeDisabled();
});

it("limits custom Messages models to distinct thinking budgets", () => {
  const profile = live.services.llm.profiles[0];
  profile.binding = "custom";
  profile.api_format = "anthropic";
  profile.models[1].model = "claude-sonnet-4-6";
  render(<Harness page="llm" />);
  fireEvent.click(screen.getByRole("button", { name: /Two.*My account/ }));
  const editor = within(screen.getByRole("region", { name: "Model settings" }));
  expect(editor.getByRole("checkbox", { name: "High" })).toBeEnabled();
  expect(editor.getByRole("checkbox", { name: "Maximum" })).toBeDisabled();
});

it("preserves the inferred custom toggle when adding a Messages budget", () => {
  const profile = live.services.llm.profiles[0];
  profile.binding = "custom";
  profile.api_format = "anthropic";
  profile.models[1].model = "unknown-alias";
  render(<Harness page="llm" />);
  fireEvent.click(screen.getByRole("button", { name: /Two.*My account/ }));
  const editor = within(screen.getByRole("region", { name: "Model settings" }));
  fireEvent.click(editor.getByRole("checkbox", { name: "Low" }));
  expect(mocks.settings.draft.services.llm.profiles[0].models[1].enabled_reasoning_efforts)
    .toEqual(["none", "high", "low"]);
});
