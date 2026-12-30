import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ChatConsultSection from "@/components/settings/ChatConsultSection";
import { getChatConsult } from "@/lib/chat-consult";
import { initI18n } from "@/i18n/init";

initI18n("en");
const store = vi.hoisted(() => ({
  registerExtension: vi.fn(),
  pendingExtensionPayload: vi.fn(),
  draftRevision: 0,
  fetch: vi.fn(),
}));
vi.mock("@/features/settings/store/SettingsStore", () => ({ useSettings: () => store }));
vi.mock("@/lib/api", () => ({ apiFetch: store.fetch, apiUrl: (path: string) => path }));

it("rejects incomplete settings before the composer reads the selection", async () => {
  store.fetch.mockResolvedValueOnce(Response.json({}));
  await expect(getChatConsult()).rejects.toThrow("Invalid chat consultation settings");
});

it("submits a single account agent or Partner and a bounded budget through Apply", async () => {
  store.fetch.mockResolvedValueOnce(Response.json({
    settings: { knowledge_bases: [], consult_partner_id: "revoked", subagent_consult_budget: null },
    agents: { "account:kb:code": "Code" },
    partners: { tutor: "Tutor" },
    bounds: [1, 12], system_budget: 5,
  })).mockResolvedValueOnce(Response.json({}));
  render(<ChatConsultSection />);
  const target = await screen.findByRole("combobox", { name: "Consult by default" });
  expect((target as HTMLSelectElement).selectedOptions[0].text).toBe("Unavailable");
  const budget = screen.getByRole("combobox", { name: "Max rounds DeepTutor may ask" });
  expect((budget as HTMLSelectElement).options).toHaveLength(13);
  fireEvent.change(target, { target: { value: "partner:tutor" } });
  expect(store.registerExtension.mock.lastCall?.[1].payload.consult_partner_id).toBe("tutor");
  fireEvent.change(target, { target: { value: "account:kb:code" } });
  fireEvent.change(budget, { target: { value: "12" } });
  const [key, extension] = store.registerExtension.mock.lastCall!;
  expect(key).toBe("chat-consult");
  expect(extension.dirty).toBe(true);
  await act(async () => { await extension.save(); });
  const [url, request] = store.fetch.mock.lastCall!;
  expect(url).toBe("/api/settings/chat-consult");
  expect(request.method).toBe("PUT");
  expect(JSON.parse(request.body)).toEqual({
    knowledge_bases: ["account:kb:code"], consult_partner_id: null, subagent_consult_budget: 12,
  });
  expect(store.registerExtension.mock.lastCall?.[1].dirty).toBe(false);
});
