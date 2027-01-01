import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

const registerExtension = vi.fn();
const pendingExtensionPayload = vi.fn(() => undefined);

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => ({
    registerExtension,
    pendingExtensionPayload,
    draftRevision: 0,
  }),
}));

const apiFetchMock = vi.fn();
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

import { ChatAutoSection } from "@/features/settings/sections/StartersSettingsSection";

const MOCK_RESPONSE = {
  settings: {
    capability_routing_enabled: false,
    capability_routing_semantic_enabled: false,
    capability_routing_modes: {
      deep_solve: { enabled: true, require_confirm: false },
      ask_questions: { enabled: true, require_confirm: false },
      deep_question: { enabled: true, require_confirm: false },
      visualize: { enabled: true, require_confirm: false },
      deep_research: { enabled: true, require_confirm: true },
      video_lesson: { enabled: true, require_confirm: true },
      math_animator: { enabled: true, require_confirm: true },
      audio_overview: { enabled: true, require_confirm: true },
    },
  },
  modes: [
    { capability: "deep_solve", available: true, supports_background: false, default_enabled: true, default_require_confirm: false, prerequisite_hint: null },
    { capability: "ask_questions", available: true, supports_background: false, default_enabled: true, default_require_confirm: false, prerequisite_hint: null },
    { capability: "deep_question", available: true, supports_background: true, default_enabled: true, default_require_confirm: false, prerequisite_hint: null },
    { capability: "visualize", available: true, supports_background: true, default_enabled: true, default_require_confirm: false, prerequisite_hint: null },
    { capability: "deep_research", available: true, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: null },
    { capability: "video_lesson", available: true, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: null },
    { capability: "math_animator", available: false, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: "Requires the optional Manim renderer module." },
    { capability: "audio_overview", available: true, supports_background: true, default_enabled: true, default_require_confirm: true, prerequisite_hint: "Attach a knowledge base or note at run time." },
  ],
};

describe("ChatAutoSection per-mode Auto routing matrix", () => {
  beforeEach(() => {
    initI18n("en");
    registerExtension.mockClear();
    pendingExtensionPayload.mockClear();
    apiFetchMock.mockResolvedValue({
      ok: true,
      json: async () => MOCK_RESPONSE,
    });
  });

  it("renders default matrix matching current behavior and shows global-off hint", async () => {
    render(<ChatAutoSection />);
    await waitFor(() => {
      expect(screen.getByText("Per-mode Auto routing")).toBeVisible();
    });
    expect(
      screen.getByText(
        "Global Auto is currently off. Changes here apply once Auto is enabled globally or for a conversation.",
      ),
    ).toBeVisible();
    expect(screen.getByText("Chat")).toBeVisible();
    expect(screen.getByText("Always-on fallback")).toBeVisible();
    expect(screen.getByText("Unavailable · Supports background · Requires the optional Manim renderer module.")).toBeVisible();

    expect(
      screen.getByRole("switch", { name: "Quiz Auto routing" }),
    ).toHaveAttribute("aria-checked", "true");
    expect(
      screen.getByRole("switch", { name: "Quiz require confirmation" }),
    ).toHaveAttribute("aria-checked", "false");
    expect(
      screen.getByRole("switch", { name: "Research require confirmation" }),
    ).toHaveAttribute("aria-checked", "true");
    expect(
      screen.getByRole("switch", { name: "Math Animator Auto routing" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Reset to defaults" }),
    ).toBeDisabled();
  });

  it("preserves require_confirm when disabling a mode and resets cleanly", async () => {
    render(<ChatAutoSection />);
    await waitFor(() => {
      expect(screen.getByRole("switch", { name: "Research Auto routing" })).toBeVisible();
    });
    const researchEnable = screen.getByRole("switch", { name: "Research Auto routing" });
    const researchConfirm = screen.getByRole("switch", { name: "Research require confirmation" });

    fireEvent.click(researchEnable);
    expect(researchEnable).toHaveAttribute("aria-checked", "false");
    expect(researchConfirm).toBeDisabled();
    expect(researchConfirm).toHaveAttribute("aria-checked", "true");

    const resetBtn = screen.getByRole("button", { name: "Reset to defaults" });
    expect(resetBtn).toBeEnabled();
    fireEvent.click(resetBtn);
    expect(researchEnable).toHaveAttribute("aria-checked", "true");
    expect(researchConfirm).toHaveAttribute("aria-checked", "true");
    expect(resetBtn).toBeDisabled();
  });
});
