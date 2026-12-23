import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import StarterSettingsPage from "@/features/settings/sections/StartersSettingsSection";

initI18n("en");

const store = vi.hoisted(() => ({
  registerExtension: vi.fn(),
  pendingExtensionPayload: vi.fn(() => undefined),
  draftRevision: 0,
  fetch: vi.fn(),
}));

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => store,
}));
vi.mock("@/lib/api", () => ({
  apiFetch: store.fetch,
  apiUrl: (path: string) => path,
}));
vi.mock("next/link", () => ({
  default: ({ children }: { children: unknown }) => children,
}));

function jsonResponse(body: unknown) {
  return Promise.resolve(Response.json(body));
}

describe("Settings Chat Auto toggle", () => {
  beforeEach(() => {
    store.registerExtension.mockReset();
    store.pendingExtensionPayload.mockReset();
    store.pendingExtensionPayload.mockReturnValue(undefined);
    store.fetch.mockReset();
    store.fetch.mockImplementation((url: string) => {
      if (url === "/api/settings/chat-starters") {
        return jsonResponse({
          settings: { trace_count: 12, ask_hint_enabled: true },
          bounds: { trace_count: [3, 100] },
        });
      }
      if (url === "/api/settings/chat-auto") {
        return jsonResponse({
          settings: {
            capability_routing_enabled: false,
            capability_routing_semantic_enabled: false,
          },
        });
      }
      if (url === "/api/settings/chat-consult") {
        return jsonResponse({
          settings: {
            knowledge_bases: [],
            consult_partner_id: null,
            subagent_consult_budget: null,
          },
          agents: {},
          partners: {},
          bounds: [1, 12],
          system_budget: 5,
        });
      }
      if (url === "/api/settings/chat-response-timeout") {
        return jsonResponse({ timeout_seconds: 120 });
      }
      return jsonResponse({});
    });
  });

  it("defaults the global Auto toggle off and can turn it on", async () => {
    render(<StarterSettingsPage />);
    const toggle = await screen.findByRole("switch", {
      name: "Automatically choose a specialized mode",
    });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    const autoRegistrations = store.registerExtension.mock.calls.filter(
      ([key]) => key === "chat-auto",
    );
    expect(autoRegistrations.at(-1)?.[1].payload).toEqual({
      capability_routing_enabled: true,
      capability_routing_semantic_enabled: false,
    });
  });

  it("defaults paraphrase recognition off and can turn it on", async () => {
    render(<StarterSettingsPage />);
    const toggle = await screen.findByRole("switch", {
      name: "Recognize paraphrases",
    });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    const autoRegistrations = store.registerExtension.mock.calls.filter(
      ([key]) => key === "chat-auto",
    );
    expect(autoRegistrations.at(-1)?.[1].payload).toEqual({
      capability_routing_enabled: false,
      capability_routing_semantic_enabled: true,
    });
  });

  it("exposes only on/off and no rule editing", async () => {
    render(<StarterSettingsPage />);
    await screen.findByRole("switch", {
      name: "Automatically choose a specialized mode",
    });
    expect(screen.queryByLabelText(/regex/i)).toBeNull();
    expect(screen.queryByLabelText(/threshold/i)).toBeNull();
    expect(screen.queryByText(/routing_config/i)).toBeNull();
    expect(screen.queryByText(/exclude_patterns/i)).toBeNull();
  });
});
