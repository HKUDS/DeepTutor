import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import MemorySettingsPage from "@/features/settings/sections/MemorySettingsSection";

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  registerExtension: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => ({
    registerExtension: mocks.registerExtension,
    pendingExtensionPayload: () => undefined,
    draftRevision: 0,
  }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("treats an admin-only memory settings response as unavailable", async () => {
  mocks.fetch.mockResolvedValue({
    ok: false,
    status: 403,
    json: async () => ({ detail: "Admin access required" }),
  });

  render(<MemorySettingsPage />);

  expect(await screen.findByText("This settings page is unavailable.")).toBeVisible();
  expect(screen.queryByText("Failed to load settings.")).toBeNull();
  await waitFor(() =>
    expect(
      mocks.registerExtension.mock.calls.some(([, ext]) => Boolean(ext?.dirty)),
    ).toBe(false),
  );
});
