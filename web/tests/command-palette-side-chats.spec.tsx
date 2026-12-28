import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { CommandPalette } from "@/components/sidebar/CommandPalette";
import { initI18n } from "@/i18n/init";
import type { SessionSummary } from "@/lib/session-api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/features/capabilities/useCapabilityCatalog", () => ({
  useCapabilityFilter: () => null,
}));
vi.mock("@/hooks/useLearningIndex", () => ({
  useLearningIndex: () => ({
    sources: { books: [], mastery: [], reading: [], watching: [], practice: [] },
    failed: [],
    settled: true,
  }),
}));
vi.mock("@/lib/auth", () => ({ fetchAuthStatus: async () => null }));
vi.mock("@/hooks/usePartnerNavigation", () => ({
  usePartnerNavigation: () => ({
    data: { partners: [], groups: [] },
    settled: true,
  }),
}));
vi.mock("@/hooks/useModules", () => ({
  useModules: () => ({ modules: null }),
  moduleRouteAvailable: () => true,
}));
vi.mock("@/hooks/useResourceIndex", async (original) => ({
  ...(await original<typeof import("@/hooks/useResourceIndex")>()),
  useResourceIndex: () => ({ rows: [], failed: [], pending: [], ready: true, retry: vi.fn() }),
}));

initI18n("en");

Element.prototype.scrollIntoView = vi.fn();

function session(
  id: string,
  preferences: SessionSummary["preferences"],
  title = id,
): SessionSummary {
  return {
    id,
    session_id: id,
    title,
    created_at: 1,
    updated_at: 1,
    message_count: 1,
    last_message: "",
    preferences,
  };
}

it("finds a Little Tutor thread from another conversation", async () => {
  render(
    <CommandPalette
      open
      onClose={vi.fn()}
      categories={[]}
      allowedSurfaces={null}
      sessions={[
        session("parent", { session_kind: "chat" }, "Fork and exec"),
        session(
          "thread",
          { session_kind: "selection_tutor", parent_session_id: "parent" },
          "Why fork returns twice",
        ),
      ]}
      onSelectSession={vi.fn()}
      onNewChat={vi.fn()}
    />,
  );
  await act(async () => {});

  expect(screen.getByText("Little Tutor")).toBeTruthy();
  expect(screen.getByText("Why fork returns twice")).toBeTruthy();
  expect(screen.getAllByText("Fork and exec").length).toBeGreaterThan(0);
});

it("finds settings pages and ways to learn by name", async () => {
  render(
    <CommandPalette open onClose={vi.fn()} categories={[]} allowedSurfaces={null} sessions={[]} onNewChat={vi.fn()} />,
  );
  await act(async () => {});
  const field = screen.getByRole("combobox");
  fireEvent.change(field, { target: { value: "appearance" } });
  expect(screen.getAllByRole("option")[0]).toHaveTextContent("Appearance");
  fireEvent.change(field, { target: { value: "immersive" } });
  expect(screen.getAllByRole("option")[0]).toHaveTextContent("Immersive Reading");
});
