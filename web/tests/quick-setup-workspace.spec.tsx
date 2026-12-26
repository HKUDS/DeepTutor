import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { mockApiFetch, mockInvalidateLLMOptionsCache, mockUseSettings } = vi.hoisted(() => ({
  mockApiFetch: vi.fn(),
  mockInvalidateLLMOptionsCache: vi.fn(),
  mockUseSettings: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "zh", language: "zh" },
  }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@/lib/api", () => ({
  apiFetch: mockApiFetch,
  apiUrl: (path: string) => path,
}));

vi.mock("@/lib/llm-options", () => ({
  invalidateLLMOptionsCache: mockInvalidateLLMOptionsCache,
}));

vi.mock("@/components/common/ProviderIcon", () => ({
  default: ({ provider }: { provider: string }) => <span data-testid={`icon-${provider}`} />,
}));

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: mockUseSettings,
}));

import { QuickModelSetupWorkspace } from "@/components/settings/QuickModelSetupWorkspace";
import type { Catalog } from "@/lib/model-catalog-types";

function emptyCatalog(): Catalog {
  return {
    version: 1,
    connections: [],
    services: {
      llm: { active_profile_id: null, active_model_id: null, profiles: [] },
      task: { active_profile_id: null, active_model_id: null, profiles: [] },
      embedding: { active_profile_id: null, active_model_id: null, profiles: [] },
      search: { active_profile_id: null, profiles: [] },
      tts: { active_profile_id: null, active_model_id: null, profiles: [] },
      stt: { active_profile_id: null, active_model_id: null, profiles: [] },
      imagegen: { active_profile_id: null, active_model_id: null, profiles: [] },
      videogen: { active_profile_id: null, active_model_id: null, profiles: [] },
    },
  };
}

function makeSettings(overrides: Record<string, unknown> = {}) {
  return {
    catalog: emptyCatalog(),
    connectionTargets: [
      {
        provider: "deepseek",
        default_base_url: "https://api.deepseek.com",
        services: {},
      },
      {
        provider: "siliconflow",
        default_base_url: "https://api.siliconflow.cn/v1",
        services: {},
      },
      {
        provider: "minimax",
        default_base_url: "https://api.minimax.io/v1",
        services: {},
      },
      {
        provider: "openai",
        default_base_url: "https://api.openai.com/v1",
        services: {},
      },
    ],
    providers: {
      llm: [],
      task: [],
      embedding: [],
      search: [],
      tts: [],
      stt: [],
      imagegen: [],
      videogen: [],
    },
    catalogEditable: true,
    settingsLoading: false,
    reloadSettings: vi.fn().mockResolvedValue(undefined),
    saveRegistry: vi.fn().mockResolvedValue(true),
    ...overrides,
  };
}

function jsonResponse(payload: unknown, ok = true, status = 200) {
  return Promise.resolve({
    ok,
    status,
    json: async () => payload,
  });
}

describe("QuickModelSetupWorkspace", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows an administrator-only notice when catalogEditable is false", () => {
    mockUseSettings.mockReturnValue(makeSettings({ catalogEditable: false }));
    render(<QuickModelSetupWorkspace />);
    expect(screen.getByText("Only administrators can manage providers.")).toBeTruthy();
    expect(screen.queryByText("quickSetup.step1.title")).toBeNull();
  });

  it("collapses the add form once settings load for returning users with an active LLM", async () => {
    const catalog = emptyCatalog();
    catalog.services.llm = {
      active_profile_id: "p1",
      active_model_id: "m1",
      profiles: [
        {
          id: "p1",
          name: "DeepSeek",
          binding: "deepseek",
          base_url: "https://api.deepseek.com",
          api_key: "***",
          api_version: "",
          models: [{ id: "m1", name: "deepseek-chat", model: "deepseek-chat" }],
        },
      ],
    };

    const { rerender } = render(
      (() => {
        mockUseSettings.mockReturnValue(
          makeSettings({ settingsLoading: true, catalogEditable: null }),
        );
        return <QuickModelSetupWorkspace />;
      })(),
    );
    expect(screen.queryByText("quickSetup.step1.title")).toBeNull();

    mockUseSettings.mockReturnValue(
      makeSettings({ catalog, settingsLoading: false, catalogEditable: true }),
    );
    rerender(<QuickModelSetupWorkspace />);

    await waitFor(() => {
      expect(screen.getByText("quickSetup.activeCard.label")).toBeTruthy();
    });
    expect(screen.queryByText("quickSetup.step1.title")).toBeNull();
  });

  it("resets manualModel when switching vendors so auto-discovered models take effect and invalidates LLM cache", async () => {
    const settings = makeSettings();
    mockUseSettings.mockReturnValue(settings);
    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({
          status: "connected",
          models: [{ id: "Qwen/Qwen3-32B" }],
        });
      }
      if (url === "/api/settings/apply/provider") {
        return jsonResponse({ catalog: emptyCatalog() });
      }
      return jsonResponse({});
    });

    render(<QuickModelSetupWorkspace />);
    // Click SiliconFlow card — must NOT prefill manualModel with recommendedModels[0].
    fireEvent.click(screen.getByText("quickSetup.vendor.siliconflow.name"));
    fireEvent.change(screen.getByPlaceholderText("sk-..."), {
      target: { value: "sk-test-siliconflow" },
    });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1);
    });

    const applyCall = mockApiFetch.mock.calls.find(
      ([url]) => url === "/api/settings/apply/provider",
    );
    expect(applyCall).toBeTruthy();
    const applyBody = JSON.parse(applyCall![1].body as string);
    // Auto-discovered Qwen/Qwen3-32B was picked rather than a prefilled recommendedModels[0].
    expect(applyBody.profile.models[0].model).toBe("Qwen/Qwen3-32B");
    expect(settings.saveRegistry).toHaveBeenCalledWith({
      kind: "task_choice",
      task: { mode: "inherit" },
    });
  });

  it("recognises a pasted DeepTutor key and sends it only to DeepTutor", async () => {
    const settings = makeSettings();
    settings.connectionTargets.push({
      provider: "deeptutor",
      default_base_url: "https://api.deeptutor.studio/v1",
      services: {},
    });
    mockUseSettings.mockReturnValue(settings);
    mockApiFetch.mockImplementation((url: string) =>
      jsonResponse(
        url === "/api/settings/test-provider"
          ? { status: "connected", models: [{ id: "kimi-k3-1-pro" }, { id: "deepseek-v4-1-flash" }] }
          : { catalog: emptyCatalog() },
      ),
    );

    render(<QuickModelSetupWorkspace />);
    const link = () => screen.getByRole("link", { name: /quickSetup\.step2\.getKeyLink/ });
    // Our own service is listed first but another vendor stays preselected.
    expect(link().getAttribute("href")).toContain("platform.deepseek.com");
    fireEvent.change(screen.getByPlaceholderText("sk-..."), { target: { value: " sk-dt-secret " } });
    expect(link().getAttribute("href")).toBe("https://deeptutor.studio/cloud/api-keys");
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1));
    const body = (path: string) =>
      JSON.parse(mockApiFetch.mock.calls.find(([url]) => url === path)![1].body as string);
    expect(body("/api/settings/test-provider")).toMatchObject({
      binding: "deeptutor",
      base_url: "https://api.deeptutor.studio/v1",
      api_key: "sk-dt-secret",
    });
    expect(body("/api/settings/apply/provider").profile.models[0].model).toBe("deepseek-v4-1-flash");
  });

  it("moves to the key field when a provider is picked", () => {
    mockUseSettings.mockReturnValue(makeSettings());
    render(<QuickModelSetupWorkspace />);
    const card = screen
      .getAllByRole("button")
      .find((button) => button.querySelector('[data-testid="icon-deepseek"]'));
    fireEvent.click(card!);
    expect(screen.getByLabelText("API Key")).toHaveFocus();
  });

  it("aligns MiniMax region selector with both Get Key link and probed base URL", async () => {
    mockUseSettings.mockReturnValue(makeSettings());
    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({
          status: "connected",
          models: [{ id: "MiniMax-M3.1-Flash" }],
        });
      }
      return jsonResponse({ catalog: emptyCatalog() });
    });

    render(<QuickModelSetupWorkspace />);
    fireEvent.click(screen.getByText("quickSetup.step1.moreProviders"));
    fireEvent.click(screen.getByText("quickSetup.vendor.minimax.name"));

    // In zh UI, China region is active by default and matches platform.minimaxi.com.
    const keyLink = screen.getByRole("link", { name: /quickSetup\.step2\.getKeyLink/ });
    expect(keyLink.getAttribute("href")).toContain("platform.minimaxi.com");

    // Switch to International region -> link switches to platform.minimax.io and base_url to api.minimax.io/v1.
    fireEvent.click(screen.getByRole("button", { name: "quickSetup.region.minimax.global" }));
    expect(keyLink.getAttribute("href")).toContain("platform.minimax.io");

    fireEvent.change(screen.getByPlaceholderText("quickSetup.placeholder.apiKey"), {
      target: { value: "minimax-global-key" },
    });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(mockApiFetch).toHaveBeenCalledWith(
        "/api/settings/test-provider",
        expect.anything(),
      );
    });
    const probeCall = mockApiFetch.mock.calls.find(
      ([url]) => url === "/api/settings/test-provider",
    );
    const probeBody = JSON.parse(probeCall![1].body as string);
    expect(probeBody.base_url).toBe("https://api.minimax.io/v1");
  });

  it("allows saving custom relays when /models probe returns unavailable", async () => {
    mockUseSettings.mockReturnValue(makeSettings());
    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({ status: "unavailable", models: [], http_status: 404 });
      }
      return jsonResponse({ catalog: emptyCatalog() });
    });

    render(<QuickModelSetupWorkspace />);
    fireEvent.click(screen.getByText("quickSetup.step1.moreProviders"));
    fireEvent.click(screen.getByText("quickSetup.vendor.custom.name"));

    fireEvent.change(screen.getByPlaceholderText("https://api.example.com/v1"), {
      target: { value: "https://relay.example.com/v1" },
    });
    fireEvent.change(screen.getByPlaceholderText("sk-..."), {
      target: { value: "sk-relay-key" },
    });
    fireEvent.change(screen.getByPlaceholderText("gpt-4o-mini"), {
      target: { value: "my-relay-model" },
    });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(screen.getByText("quickSetup.success.probeSkipped")).toBeTruthy();
    });
    expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1);
  });

  it("clears apiKey and resets visibility when switching vendors to prevent credential disclosure", () => {
    mockUseSettings.mockReturnValue(makeSettings());
    render(<QuickModelSetupWorkspace />);

    const keyInput = screen.getByPlaceholderText("sk-...") as HTMLInputElement;
    fireEvent.change(keyInput, { target: { value: "sk-deepseek-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "quickSetup.action.showKey" }));
    expect(keyInput.value).toBe("sk-deepseek-secret");
    expect(keyInput.type).toBe("text");

    // Re-clicking the active vendor preserves the key being typed.
    fireEvent.click(screen.getByText("quickSetup.vendor.deepseek.name"));
    expect(keyInput.value).toBe("sk-deepseek-secret");

    // Switching to another vendor clears the key and hides it again.
    fireEvent.click(screen.getByText("quickSetup.vendor.siliconflow.name"));
    expect(keyInput.value).toBe("");
    expect(keyInput.type).toBe("password");

    // Submitting without re-entering a key is blocked client-side and never probes the new vendor.
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));
    expect(screen.getByText("quickSetup.error.missingKeyTitle")).toBeTruthy();
    expect(mockApiFetch).not.toHaveBeenCalled();
  });

  it("clears apiKey when switching provider regions so credentials are re-confirmed", () => {
    mockUseSettings.mockReturnValue(makeSettings());
    render(<QuickModelSetupWorkspace />);

    fireEvent.click(screen.getByText("quickSetup.step1.moreProviders"));
    fireEvent.click(screen.getByText("quickSetup.vendor.minimax.name"));

    const keyInput = screen.getByPlaceholderText("quickSetup.placeholder.apiKey") as HTMLInputElement;
    fireEvent.change(keyInput, { target: { value: "minimax-cn-secret" } });
    expect(keyInput.value).toBe("minimax-cn-secret");

    // Clicking the already-active China region keeps the entered key.
    fireEvent.click(screen.getByRole("button", { name: "quickSetup.region.minimax.cn" }));
    expect(keyInput.value).toBe("minimax-cn-secret");

    // Switching to International clears the key so the CN key cannot be sent to the global endpoint.
    fireEvent.click(screen.getByRole("button", { name: "quickSetup.region.minimax.global" }));
    expect(keyInput.value).toBe("");

    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));
    expect(screen.getByText("quickSetup.error.missingKeyTitle")).toBeTruthy();
    expect(mockApiFetch).not.toHaveBeenCalled();
  });

  it("never picks an embedding model without services metadata as the default chat model", async () => {
    const settings = makeSettings();
    mockUseSettings.mockReturnValue(settings);
    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({
          status: "connected",
          // Neither entry carries `services` metadata and neither matches OpenAI's recommended list.
          models: [{ id: "text-embedding-3-small" }, { id: "gpt-5.4" }],
        });
      }
      if (url === "/api/settings/apply/provider") {
        return jsonResponse({ catalog: emptyCatalog() });
      }
      return jsonResponse({});
    });

    render(<QuickModelSetupWorkspace />);
    fireEvent.click(screen.getByText("quickSetup.step1.moreProviders"));
    fireEvent.click(screen.getByText("quickSetup.vendor.openai.name"));
    fireEvent.change(screen.getByPlaceholderText("sk-..."), {
      target: { value: "sk-openai-test" },
    });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1);
    });

    const applyCall = mockApiFetch.mock.calls.find(
      ([url]) => url === "/api/settings/apply/provider",
    );
    expect(applyCall).toBeTruthy();
    const applyBody = JSON.parse(applyCall![1].body as string);
    expect(applyBody.profile.models[0].model).toBe("gpt-5.4");
    expect(applyBody.profile.models[0].model).not.toBe("text-embedding-3-small");
  });

  it("discards an in-flight probe response when switching vendors so it cannot save or clear the new key", async () => {
    const settings = makeSettings();
    mockUseSettings.mockReturnValue(settings);

    let resolveDeepSeekProbe!: (value: unknown) => void;
    const deepSeekProbePromise = new Promise((resolve) => {
      resolveDeepSeekProbe = resolve;
    });

    mockApiFetch.mockImplementation((url: string, init?: { body?: string }) => {
      if (url === "/api/settings/test-provider") {
        const body = JSON.parse(init?.body ?? "{}");
        if (body.binding === "deepseek") {
          return deepSeekProbePromise;
        }
        return jsonResponse({
          status: "connected",
          models: [{ id: "Qwen/Qwen3-32B" }],
        });
      }
      if (url === "/api/settings/apply/provider") {
        return jsonResponse({ catalog: emptyCatalog() });
      }
      return jsonResponse({});
    });

    render(<QuickModelSetupWorkspace />);

    // 1. Submit DeepSeek with its probe held open.
    const keyInput = screen.getByPlaceholderText("sk-...") as HTMLInputElement;
    fireEvent.change(keyInput, { target: { value: "sk-deepseek" } });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(mockApiFetch).toHaveBeenCalledWith(
        "/api/settings/test-provider",
        expect.anything(),
      );
    });

    // 2. Switch to SiliconFlow while DeepSeek's probe is still pending, then type a new key.
    fireEvent.click(screen.getByText("quickSetup.vendor.siliconflow.name"));
    expect(keyInput.value).toBe("");
    fireEvent.change(keyInput, { target: { value: "sk-siliconflow-new" } });
    expect(keyInput.value).toBe("sk-siliconflow-new");

    // 3. Release the stale DeepSeek probe response.
    resolveDeepSeekProbe({
      ok: true,
      status: 200,
      json: async () => ({
        status: "connected",
        models: [{ id: "deepseek-chat" }],
      }),
    });

    // Give microtasks time to flush.
    await new Promise((resolve) => setTimeout(resolve, 20));

    // Stale DeepSeek response must NOT call apply/provider, show success, or clear the new key.
    const applyCalls = mockApiFetch.mock.calls.filter(
      ([url]) => url === "/api/settings/apply/provider",
    );
    expect(applyCalls).toHaveLength(0);
    expect(screen.queryByText("quickSetup.success.title")).toBeNull();
    expect(keyInput.value).toBe("sk-siliconflow-new");

    // 4. Submitting SiliconFlow works immediately (not stuck in submitting state).
    const submitButton = screen.getByRole("button", {
      name: /quickSetup\.action\.verifyAndEnable/,
    }) as HTMLButtonElement;
    expect(submitButton.disabled).toBe(false);
    fireEvent.click(submitButton);

    await waitFor(() => {
      expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1);
    });
    const finalApplyCall = mockApiFetch.mock.calls.find(
      ([url]) => url === "/api/settings/apply/provider",
    );
    expect(finalApplyCall).toBeTruthy();
    const finalApplyBody = JSON.parse(finalApplyCall![1].body as string);
    expect(finalApplyBody.profile.binding).toBe("siliconflow");
    expect(finalApplyBody.profile.api_key).toBe("sk-siliconflow-new");
  });

  it("locks vendor switching while /api/settings/apply/provider is in flight so save, cache, and UI stay in sync", async () => {
    const settings = makeSettings();
    mockUseSettings.mockReturnValue(settings);

    let resolveApply!: (value: unknown) => void;
    const applyPromise = new Promise((resolve) => {
      resolveApply = resolve;
    });

    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({
          status: "connected",
          models: [{ id: "deepseek-chat" }],
        });
      }
      if (url === "/api/settings/apply/provider") {
        return applyPromise;
      }
      return jsonResponse({});
    });

    render(<QuickModelSetupWorkspace />);
    const keyInput = screen.getByPlaceholderText("sk-...") as HTMLInputElement;
    fireEvent.change(keyInput, { target: { value: "sk-deepseek" } });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    // Wait until /api/settings/apply/provider has been dispatched.
    await waitFor(() => {
      expect(mockApiFetch).toHaveBeenCalledWith(
        "/api/settings/apply/provider",
        expect.anything(),
      );
    });

    // While apply is in flight, vendor switching is disabled so client state cannot drift from server save.
    const siliconflowButton = screen
      .getByText("quickSetup.vendor.siliconflow.name")
      .closest("button") as HTMLButtonElement;
    expect(siliconflowButton.disabled).toBe(true);
    fireEvent.click(siliconflowButton);

    // Complete the apply response -> cache invalidation, reloadSettings, and success card must all run.
    resolveApply({
      ok: true,
      status: 200,
      json: async () => ({ catalog: emptyCatalog() }),
    });

    await waitFor(() => {
      expect(screen.getByText("quickSetup.success.title")).toBeTruthy();
    });
    expect(mockInvalidateLLMOptionsCache).toHaveBeenCalledTimes(1);
    expect(settings.reloadSettings).toHaveBeenCalledTimes(1);
  });

  it("activates metadata-admitted models without re-filtering them out and keeps the success picker aligned", async () => {
    const settings = makeSettings();
    mockUseSettings.mockReturnValue(settings);
    mockApiFetch.mockImplementation((url: string) => {
      if (url === "/api/settings/test-provider") {
        return jsonResponse({
          status: "connected",
          models: [
            { id: "acme/chat-embed-v1", services: ["llm"] },
            { id: "my-video-assistant", services: ["llm"] },
          ],
        });
      }
      if (url === "/api/settings/apply/provider") {
        return jsonResponse({ catalog: emptyCatalog() });
      }
      return jsonResponse({});
    });

    render(<QuickModelSetupWorkspace />);
    fireEvent.click(screen.getByText("quickSetup.step1.moreProviders"));
    fireEvent.click(screen.getByText("quickSetup.vendor.openai.name"));
    fireEvent.change(screen.getByPlaceholderText("sk-..."), {
      target: { value: "sk-openai-meta" },
    });
    fireEvent.click(screen.getByRole("button", { name: /quickSetup\.action\.verifyAndEnable/ }));

    await waitFor(() => {
      expect(screen.getByText("quickSetup.success.title")).toBeTruthy();
    });

    const applyCall = mockApiFetch.mock.calls.find(
      ([url]) => url === "/api/settings/apply/provider",
    );
    const applyBody = JSON.parse(applyCall![1].body as string);
    expect(applyBody.profile.models[0].model).toBe("acme/chat-embed-v1");

    const picker = screen.getByRole("combobox") as HTMLSelectElement;
    expect(picker.value).toBe("acme/chat-embed-v1");
  });
});
