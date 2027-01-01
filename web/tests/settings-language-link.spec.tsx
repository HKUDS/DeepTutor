import React, { useEffect } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import SettingsOverview from "@/components/settings/SettingsOverview";
import { LANGUAGE_EVENT } from "@/context/app-shell-storage";
import {
  SettingsProvider,
  defaultCatalog,
  useSettings,
} from "@/features/settings/store/SettingsStore";
import { UiSettingsProvider } from "@/features/settings/store/UiSettingsProvider";

const mocks = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
const t = (key: string, values?: Record<string, unknown>) =>
  key.replace(/{{(.*?)}}/g, (_, name) => String(values?.[name] ?? name));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t, i18n: { language: "en" } }),
  initReactI18next: { type: "3rdParty", init: () => {} },
}));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({
    codeBlockTheme: "github",
    codeBlockShowLineNumbers: false,
    codeBlockWrapLongLines: false,
  }),
}));
vi.mock("@/lib/llm-options", () => ({
  invalidateLLMOptionsCache: vi.fn(),
  listLLMOptions: vi.fn(async () => ({ active: null, options: [] })),
}));
vi.mock("@/components/settings/AgentSetupHelp", () => ({
  default: () => null,
}));

type Pair = { language: string; response_language: string };
let saved: Pair;
let stored: { catalog?: unknown; extensions?: Record<string, unknown> } | null;
let settings: ReturnType<typeof useSettings>;

const reply = (body: unknown) => ({
  ok: true,
  status: 200,
  json: async () => body,
});

beforeEach(() => {
  localStorage.clear();
  saved = { language: "en", response_language: "en" };
  stored = null;
  mocks.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/api/settings")
      return reply({
        catalog: defaultCatalog(),
        ui: { theme: "snow", ...saved },
      });
    if (url === "/api/settings/draft") {
      if (method === "PUT") stored = JSON.parse(String(init?.body));
      if (method === "DELETE") stored = null;
      return reply({ draft: stored });
    }
    if (url === "/api/settings/apply") {
      stored = null;
      return reply({ catalog: defaultCatalog() });
    }
    if (url === "/api/settings/ui" && method === "PUT") {
      const { language, response_language } = JSON.parse(String(init?.body));
      saved = { language, response_language };
    }
    return reply({});
  });
});

function Capture() {
  const value = useSettings();
  useEffect(() => {
    settings = value;
  }, [value]);
  return null;
}

async function open() {
  render(
    <SettingsProvider>
      <UiSettingsProvider>
        <Capture />
        <SettingsOverview />
      </UiSettingsProvider>
    </SettingsProvider>,
  );
  await waitFor(() => expect(settings.settingsLoading).toBe(false));
}

const choose = (label: string, value: string) =>
  act(async () => {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  });
const chooseInterface = (value: string) => choose("Interface language", value);
const chooseOutput = (value: string) => choose("Model output language", value);
const expectPair = (language: string, output: string) => {
  expect(screen.getByLabelText("Interface language")).toHaveValue(language);
  expect(screen.getByLabelText("Model output language")).toHaveValue(output);
};
const notice = () => screen.getByRole("status").textContent;
const LINKED =
  "Will also change from English to 简体中文 when you apply.";

it("announces a linked output change and applies both languages", async () => {
  await open();
  expect(notice()).toBe("");
  await chooseInterface("zh");
  expectPair("zh", "zh");
  expect(notice()).toBe(LINKED);
  expect(saved).toEqual({ language: "en", response_language: "en" });

  await act(() => settings.applyCatalog());
  expect(saved).toEqual({ language: "zh", response_language: "zh" });
  expect(notice()).toBe("");
});

it("keeps the previous output language on request and returns focus to it", async () => {
  await open();
  await chooseInterface("zh");
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Keep English" }));
  });
  expectPair("zh", "en");
  expect(notice()).toBe("");
  expect(screen.getByLabelText("Model output language")).toHaveFocus();
  await chooseInterface("fr");
  expectPair("fr", "en");

  await act(() => settings.applyCatalog());
  expect(saved).toEqual({ language: "fr", response_language: "en" });
});

it("discards a linked change without writing preferences", async () => {
  await open();
  await chooseInterface("zh");
  await act(() => settings.discardDraft());
  expectPair("en", "en");
  expect(notice()).toBe("");
  expect(
    mocks.fetch.mock.calls.filter(([url]) => url === "/api/settings/ui"),
  ).toHaveLength(0);
});

it("follows repeated interface changes and clears when they are undone", async () => {
  await open();
  await chooseInterface("fr");
  await chooseInterface("zh");
  expect(notice()).toBe(LINKED);
  await chooseInterface("en");
  expectPair("en", "en");
  expect(notice()).toBe("");
  expect(settings.hasUnsavedChanges).toBe(false);
});

it("does not replace an output language picked to match the interface", async () => {
  saved = { language: "en", response_language: "zh" };
  await open();
  await chooseOutput("en");
  await chooseInterface("ja");
  expectPair("ja", "en");
  expect(notice()).toBe("");
});

it("does not replace a drafted pick that the interface later matches", async () => {
  await open();
  await chooseOutput("zh");
  await chooseInterface("zh");
  expect(notice()).toBe("");
  await chooseInterface("fr");
  expectPair("fr", "zh");
});

it("keeps a saved independent output language when the interface passes through it", async () => {
  saved = { language: "zh", response_language: "en" };
  await open();
  await chooseInterface("en");
  await chooseInterface("ja");
  expectPair("ja", "en");
  expect(notice()).toBe("");
});

it("restores the notice, and the link, with a saved draft", async () => {
  await open();
  await chooseInterface("zh");
  await act(() => settings.saveDraft());
  cleanup();
  await open();
  await waitFor(() => expect(notice()).toBe(LINKED));
  await chooseInterface("fr");
  expectPair("fr", "fr");
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Keep English" }));
  });
  expectPair("fr", "en");
});

it("restores a drafted output pick without linking it", async () => {
  saved = { language: "en", response_language: "zh" };
  await open();
  await chooseOutput("en");
  await act(() => settings.saveDraft());
  cleanup();
  await open();
  await waitFor(() => expectPair("en", "en"));
  await chooseInterface("ja");
  expectPair("ja", "en");
});

it("drops a restored linked change when the desktop menu takes over", async () => {
  await open();
  await chooseInterface("zh");
  await act(() => settings.saveDraft());
  cleanup();
  await open();
  await waitFor(() => expect(notice()).toBe(LINKED));
  await act(async () => {
    window.dispatchEvent(
      new CustomEvent(LANGUAGE_EVENT, {
        detail: { language: "fr", source: "desktop" },
      }),
    );
  });
  expectPair("fr", "en");
  expect(notice()).toBe("");
});
