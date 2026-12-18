import React, { useEffect } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  SettingsProvider,
  defaultCatalog,
  useSettings,
  type Catalog,
} from "@/features/settings/store/SettingsStore";
import { modelTestFingerprint, modelTestKey } from "@/lib/model-settings";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";
import { QuickModelSetupWorkspace } from "@/components/settings/QuickModelSetupWorkspace";

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  router: { push: vi.fn() },
}));
vi.mock("@/lib/api", () => ({
  apiUrl: (url: string) => url,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));
vi.mock("next/navigation", () => ({ useRouter: () => mocks.router }));
vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({ enabled: false, authenticated: true, statusAvailable: true }),
}));
function translate(key: string) {
  return key;
}
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translate }),
}));
const shell = {
  codeBlockTheme: "github",
  codeBlockShowLineNumbers: true,
  codeBlockWrapLongLines: false,
  setCodeBlockTheme: vi.fn(),
  setCodeBlockShowLineNumbers: vi.fn(),
  setCodeBlockWrapLongLines: vi.fn(),
};
vi.mock("@/context/AppShellContext", () => ({ useAppShell: () => shell }));
vi.mock("@/lib/llm-options", () => ({
  invalidateLLMOptionsCache: vi.fn(),
}));

let settings: ReturnType<typeof useSettings>;
function Capture() {
  const value = useSettings();
  useEffect(() => {
    settings = value;
  }, [value]);
  return null;
}
class Stream {
  static latest: Stream;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  close = vi.fn();
  constructor() {
    Stream.latest = this;
  }
  emit(entry: object) {
    this.onmessage?.({ data: JSON.stringify(entry) });
  }
}
function fixture(): Catalog {
  const catalog = defaultCatalog();
  for (const service of ["llm", "task"] as const) {
    catalog.services[service] = {
      active_profile_id: `${service}-first`,
      active_model_id: `${service}-first-model`,
      profiles: ["first", "second"].map((name) => ({
        id: `${service}-${name}`,
        name,
        binding: "custom",
        base_url: "https://example.invalid/v1",
        api_key: "test-key",
        api_version: "",
        models: [
          {
            id: `${service}-${name}-model`,
            name,
            model: `${service}-${name}-model`,
          },
        ],
      })),
    };
  }
  return catalog;
}
function reply(payload: unknown, ok = true) {
  return { ok, status: ok ? 200 : 500, json: async () => payload };
}
let live: Catalog;
beforeEach(() => {
  updateRecoveryPrincipal(null);
  live = fixture();
  vi.stubGlobal("EventSource", Stream);
  mocks.fetch.mockImplementation(async (url: string) => {
    if (url === "/api/settings")
      return reply({
        catalog: live,
        ui: { theme: "snow", language: "en" },
      });
    if (url === "/api/settings/draft") return reply({ draft: null });
    if (url.includes("/start")) return reply({ run_id: "run-one" });
    return reply({});
  });
});
async function mount() {
  render(
    <SettingsProvider>
      <Capture />
    </SettingsProvider>,
  );
  await waitFor(() => expect(settings.catalogEditable).toBe(true));
}

it("probes the addressed task model, keeps edits made during SSE, and ignores late events", async () => {
  await mount();
  await act(async () =>
    settings.runDetailedTest("task", {
      profileId: "task-second",
      modelId: "task-second-model",
    }),
  );
  const [, options] = mocks.fetch.mock.calls.find(([url]) =>
    String(url).includes("tests/task/start"),
  )!;
  const sent = JSON.parse(options.body).catalog;
  expect(sent.services.task.mode).toBe("profiles");
  expect(sent.services.task.active_model_id).toBe("task-second-model");
  expect(settings.draft.services.task.active_model_id).toBe(
    "task-first-model",
  );
  act(() =>
    settings.mutateCatalog((next) => {
      next.services.task.profiles[1].base_url =
        "https://changed.invalid/v1";
    }),
  );
  act(() => {
    Stream.latest.emit({
      type: "context_window",
      context_window: 128000,
      source: "metadata",
    });
    Stream.latest.emit({ type: "completed", message: "OK", catalog: live });
    Stream.latest.emit({ type: "failed", message: "Late stale event" });
  });
  const key = modelTestKey("task", "task-second", "task-second-model");
  expect(settings.modelTests[key].state).toBe("success");
  expect(settings.modelTests[key].fingerprint).not.toBe(
    modelTestFingerprint(
      settings.draft,
      "task",
      "task-second",
      "task-second-model",
    ),
  );
  expect(settings.draft.services.task.profiles[1].base_url).toBe(
    "https://changed.invalid/v1",
  );
  expect(
    settings.draft.services.task.profiles[1].models[0].context_window,
  ).toBeUndefined();
  expect(settings.testRunning).toBeNull();
  expect(Stream.latest.close).toHaveBeenCalledOnce();
});

it("saving rebases a successful test onto masked credentials without promoting other drafts", async () => {
  await mount();
  await act(async () =>
    settings.runDetailedTest("llm", {
      profileId: "llm-first",
      modelId: "llm-first-model",
    }),
  );
  act(() => Stream.latest.emit({ type: "completed", message: "OK" }));
  const masked = structuredClone(live);
  masked.services.llm.profiles[0].api_key = "***";
  let finish!: (value: unknown) => void;
  mocks.fetch.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  let saving!: Promise<boolean>;
  act(() => {
    saving = settings.saveProvider("llm", "llm-first");
  });
  act(() =>
    settings.mutateCatalog((next) => {
      next.services.task.profiles[0].name = "New unsaved task name";
    }),
  );
  await act(async () => {
    finish(reply({ catalog: masked, draft: null }));
    await saving;
  });
  expect(settings.draft.services.llm.profiles[0].api_key).toBe("***");
  expect(settings.draft.services.task.profiles[0].name).toBe(
    "New unsaved task name",
  );
  const key = modelTestKey("llm", "llm-first", "llm-first-model");
  expect(settings.modelTests[key].fingerprint).toBe(
    modelTestFingerprint(
      settings.draft,
      "llm",
      "llm-first",
      "llm-first-model",
    ),
  );
});

it("a failed provider save leaves every draft field intact and reports failure", async () => {
  await mount();
  act(() =>
    settings.mutateCatalog((next) => {
      next.services.llm.profiles[0].api_key = "unsaved-new-key";
    }),
  );
  const before = structuredClone(settings.draft);
  mocks.fetch.mockResolvedValueOnce(
    reply({ detail: "Cannot write settings" }, false),
  );
  let saved = true;
  await act(async () => {
    saved = await settings.saveProvider("llm", "llm-first");
  });
  expect(saved).toBe(false);
  expect(settings.draft).toEqual(before);
  expect(settings.catalog).toEqual(live);
  expect(settings.applying).toBe(false);
});

it("saving credentials for a retained task provider does not switch away from chat inheritance", async () => {
  live.services.task.mode = "inherit";
  await mount();
  mocks.fetch.mockResolvedValueOnce(reply({ catalog: live, draft: null }));
  await act(async () => {
    await settings.saveProvider("task", "task-first");
  });
  const [, options] = mocks.fetch.mock.calls.find(
    ([url]) => url === "/api/settings/apply/provider",
  )!;
  expect(JSON.parse(options.body).activate).toBe(false);
  expect(settings.draft.services.task.mode).toBe("inherit");
});

const modelSave = {
  provider: () => settings.saveProvider("llm", "llm-first"),
  registry: () => settings.saveRegistry({
    kind: "default",
    service: "llm",
    profile_id: "llm-first",
    model_id: "llm-first-model",
  }),
};
function modelWrites() {
  return mocks.fetch.mock.calls
    .map(([url]) => url)
    .filter((url) => url.startsWith("/api/settings/apply/"));
}
function deferNextRequest() {
  let finish!: (result: unknown) => void;
  const pending = new Promise((resolve) => { finish = resolve; });
  mocks.fetch.mockReturnValueOnce(pending);
  return finish;
}

it.each([
  ["provider", "registry", true],
  ["registry", "provider", true],
  ["provider", "registry", false],
  ["registry", "provider", false],
] as const)(
  "a %s save blocks a same-tick %s save until settlement (success=%s)",
  async (first, second, success) => {
    await mount();
    const finish = deferNextRequest();
    let pending!: Promise<boolean>;
    await act(async () => {
      pending = modelSave[first]();
      await expect(modelSave[second]()).resolves.toBe(false);
    });
    expect(modelWrites()).toEqual([`/api/settings/apply/${first}`]);
    expect(settings.applying).toBe(true);
    await act(async () => {
      finish(reply({ catalog: live, draft: null }, success));
      await expect(pending).resolves.toBe(success);
    });
    expect(settings.applying).toBe(false);
    mocks.fetch.mockResolvedValueOnce(reply({ catalog: live, draft: null }));
    await act(async () => {
      await expect(modelSave[second]()).resolves.toBe(true);
    });
    expect(modelWrites()).toEqual([
      `/api/settings/apply/${first}`,
      `/api/settings/apply/${second}`,
    ]);
  },
);

it("a previous account's delayed save cannot release the new account's pending save", async () => {
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: "alice" });
  await mount();
  const finishOld = deferNextRequest();
  let oldSave!: Promise<boolean>;
  act(() => { oldSave = modelSave.registry(); });
  await act(async () => {
    updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: "bob" });
  });
  expect(settings.applying).toBe(false);
  const finishNew = deferNextRequest();
  let newSave!: Promise<boolean>;
  act(() => { newSave = modelSave.provider(); });
  await act(async () => {
    finishOld(reply({ catalog: defaultCatalog(), draft: null }));
    await expect(oldSave).resolves.toBe(false);
  });
  expect(settings.catalog).toEqual(live);
  expect(settings.applying).toBe(true);
  await expect(modelSave.registry()).resolves.toBe(false);
  expect(modelWrites()).toEqual(["/api/settings/apply/registry", "/api/settings/apply/provider"]);
  await act(async () => {
    finishNew(reply({ catalog: live, draft: null }));
    await expect(newSave).resolves.toBe(true);
  });
  expect(settings.applying).toBe(false);
});

it("locks the other quick setup writes until a local login save settles", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => Response.json({
    enabled: true,
    agents: [{
      id: "codex", name: "Codex", status: "ready", binding: "codex_cli",
      capabilities: ["inference"], models: [{ id: "codex-cli/account/a", name: "a" }],
    }],
  }));
  render(
    <SettingsProvider>
      <Capture />
      <QuickModelSetupWorkspace />
    </SettingsProvider>,
  );
  const connect = await screen.findByText("Set as default");
  fireEvent.click(screen.getByText("quickSetup.action.addModel"));
  const submit = screen.getByRole("button", { name: /quickSetup.action.verifyAndEnable/ });
  const switcher = screen.getByLabelText("quickSetup.activeCard.switchLabel");
  expect(switcher).toBeEnabled();
  const finish = deferNextRequest();
  fireEvent.click(connect);
  expect(switcher).toBeDisabled();
  expect(submit).toBeDisabled();
  fireEvent.change(switcher, { target: { value: "llm-second::llm-second-model" } });
  expect(mocks.fetch.mock.calls.some(([url]) => url === "/api/settings/apply/registry")).toBe(false);
  const [, request] = mocks.fetch.mock.calls.find(([url]) => url === "/api/settings/apply/provider")!;
  const { profile, active_model_id } = JSON.parse(request.body);
  const catalog = structuredClone(live);
  catalog.services.llm.profiles.push(profile);
  catalog.services.llm.active_profile_id = profile.id;
  catalog.services.llm.active_model_id = active_model_id;
  await act(async () => finish(reply({ catalog, draft: null })));
  expect(switcher).toBeEnabled();
  expect(settings.draftState).toBe("clean");
  expect(settings.draft.services.llm.active_profile_id).toBe(profile.id);
});

it("activates a new local model without replacing existing providers or task selections", async () => {
  await mount();
  const profile = {
    id: "local", name: "Codex CLI", binding: "codex_cli", api_key: "", base_url: "", api_version: "",
    models: [{
      id: "new-model", name: "a", model: "codex-cli/account/a",
      codex_supported_reasoning_levels: ["low", "high"], capabilities: { vision: true },
    }],
  };
  const updated = structuredClone(live);
  const llm = updated.services.llm;
  llm.profiles.push(profile);
  llm.active_profile_id = profile.id;
  llm.active_model_id = profile.models[0].id;
  mocks.fetch.mockResolvedValueOnce(reply({ catalog: updated, draft: null }));
  await act(async () => { await settings.saveProvider("llm", profile); });
  const [, request] = mocks.fetch.mock.calls.find(([url]) => url === "/api/settings/apply/provider")!;
  expect(JSON.parse(request.body)).toEqual({
    service: "llm", profile, activate: true, active_model_id: profile.models[0].id,
  });
  expect(settings.catalog).toEqual(updated);
  expect(settings.draft).toEqual(updated);
  expect(settings.draftState).toBe("clean");
  expect(await settings.saveProvider("llm", profile)).toBe(false);
});
