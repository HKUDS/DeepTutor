import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type {
  Catalog,
  SettingsContextValue,
} from "@/features/settings/store/SettingsStore";
import { TaskModelsWorkspace } from "@/components/settings/TaskModelsWorkspace";

const mocks = vi.hoisted(() => ({ settings: {} as SettingsContextValue }));
vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => mocks.settings,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

let draft: Catalog;
beforeEach(() => {
  const empty = () => ({
    active_profile_id: null,
    active_model_id: null,
    profiles: [],
  });
  draft = {
    version: 1,
    connections: [],
    services: {
      llm: {
        active_profile_id: "p",
        active_model_id: "small",
        profiles: [
          {
            id: "p",
            name: "My account",
            binding: "custom",
            api_key: "",
            base_url: "",
            api_version: "",
            models: [{ id: "small", name: "Small", model: "small-1" }],
          },
        ],
      },
      task: { ...empty(), mode: "inherit" },
      embedding: empty(),
      search: empty(),
      tts: empty(),
      stt: empty(),
      imagegen: empty(),
      videogen: empty(),
    },
  };
  mocks.settings = {
    draft,
    providers: { llm: [] },
    taskKinds: [{ id: "session_title", group: "chat" }],
    catalogEditable: true,
    applying: false,
    mutateCatalog: vi.fn(),
  } as unknown as SettingsContextValue;
});
const title = () =>
  screen.getByRole("combobox", { name: "Conversation titles" });

it("names the drafted global model under a task that follows it", () => {
  draft.services.task.mode = "reference";
  draft.services.task.selection = { profile_id: "p", model_id: "small" };
  render(<TaskModelsWorkspace />);
  expect(title()).toHaveValue("global");
  expect(title()).toHaveAccessibleDescription("Small · My account");
});

it("does not guess a model while the global choice follows the chat", () => {
  render(<TaskModelsWorkspace />);
  expect(title()).toHaveAccessibleDescription("Follow the chat model");
});

it("shows a removed model as unavailable and says the task runs on the chat model", () => {
  draft.services.task.mode = "reference";
  draft.services.task.selection = { profile_id: "p", model_id: "small" };
  draft.services.task.overrides = {
    session_title: {
      mode: "reference",
      selection: { profile_id: "p", model_id: "gone" },
    },
  };
  render(<TaskModelsWorkspace />);
  expect(title()).toHaveDisplayValue(
    "Selected model is unavailable — choose another",
  );
  expect(title()).toHaveAccessibleDescription("Follow the chat model");
});

it("does not call a task stored as following the chat model unavailable", () => {
  draft.services.task.overrides = { session_title: { mode: "inherit" } };
  render(<TaskModelsWorkspace />);
  expect(title()).toHaveDisplayValue("Follow the chat model");
});

it("makes no claim about a model that still exists but has a blank ID", () => {
  draft.services.llm.profiles[0].models.push({ id: "blank", name: "", model: "" });
  draft.services.task.overrides = {
    session_title: {
      mode: "reference",
      selection: { profile_id: "p", model_id: "blank" },
    },
  };
  render(<TaskModelsWorkspace />);
  expect(title()).toHaveDisplayValue(
    "Selected model is unavailable — choose another",
  );
  expect(title()).not.toHaveAccessibleDescription();
});
