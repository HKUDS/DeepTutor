// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiFetchMock = vi.fn();
const reloadSettingsMock = vi.fn();
let mockCatalogEditable = true;
let mockHasUnsavedChanges = false;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) => {
      if (key === "settings.modelCatalog.bundledSource") {
        return `Bundled snapshot (${String(params?.date ?? "")})`;
      }
      if (key === "settings.modelCatalog.remoteSource") {
        return `Synced online (${String(params?.date ?? "")})`;
      }
      if (!params) return key;
      return Object.entries(params).reduce(
        (acc, [k, v]) => acc.replace(`{{${k}}}`, String(v)),
        `${key}:${JSON.stringify(params)}`,
      );
    },
    i18n: { resolvedLanguage: "en", language: "en" },
  }),
}));

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => ({
    catalogEditable: mockCatalogEditable,
    hasUnsavedChanges: mockHasUnsavedChanges,
    reloadSettings: reloadSettingsMock,
  }),
}));

import { ModelCatalogStatusBar } from "../components/settings/ModelCatalogStatusBar";

describe("ModelCatalogStatusBar", () => {
  beforeEach(() => {
    mockCatalogEditable = true;
    mockHasUnsavedChanges = false;
    apiFetchMock.mockReset();
    reloadSettingsMock.mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  it("loads bundled snapshot metadata and refreshes online on demand", async () => {
    apiFetchMock
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          source: "bundled",
          url: "https://models.dev/api.json",
          snapshot_date: "2026-12-31",
          fetched_at: null,
          provider_count: 330,
          model_count: 10923,
          last_error: null,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          source: "remote",
          url: "https://models.dev/api.json",
          snapshot_date: "2026-12-31",
          fetched_at: "2026-12-31T08:00:00Z",
          provider_count: 332,
          model_count: 10950,
          last_error: null,
        }),
      });

    render(<ModelCatalogStatusBar />);

    await waitFor(() => {
      expect(screen.getByTestId("model-catalog-status-bar").textContent).toContain(
        "Bundled snapshot (2026-12-31)",
      );
    });

    fireEvent.click(screen.getByTestId("refresh-model-catalog-button"));

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith(
        "/api/settings/model-catalog/refresh",
        { method: "POST" },
      );
      expect(screen.getByTestId("model-catalog-status-bar").textContent).toContain(
        "Synced online (2026-12-31)",
      );
      expect(screen.getByTestId("model-catalog-status-bar").textContent).toContain(
        "settings.modelCatalog.refreshed",
      );
    });
    expect(reloadSettingsMock).toHaveBeenCalledTimes(1);
  });

  it("surfaces error feedback when online refresh fails without discarding status", async () => {
    apiFetchMock
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          source: "bundled",
          url: "https://models.dev/api.json",
          snapshot_date: "2026-12-31",
          fetched_at: null,
          provider_count: 330,
          model_count: 10923,
          last_error: null,
        }),
      })
      .mockResolvedValueOnce({
        ok: false,
        json: async () => ({ detail: "Timed out while fetching models.dev catalog." }),
      });

    render(<ModelCatalogStatusBar />);

    await waitFor(() => {
      expect(screen.getByTestId("model-catalog-status-bar").textContent).toContain(
        "Bundled snapshot (2026-12-31)",
      );
    });

    fireEvent.click(screen.getByTestId("refresh-model-catalog-button"));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain(
        "Timed out while fetching models.dev catalog.",
      );
    });
    expect(reloadSettingsMock).not.toHaveBeenCalled();
  });

  it("omits empty parentheses when snapshot_date is blank", async () => {
    apiFetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        source: "bundled",
        url: "https://models.dev/api.json",
        snapshot_date: "",
        fetched_at: null,
        provider_count: 0,
        model_count: 0,
        last_error: null,
      }),
    });

    render(<ModelCatalogStatusBar />);

    await waitFor(() => {
      const text = screen.getByTestId("model-catalog-status-bar").textContent ?? "";
      expect(text).toContain("Bundled snapshot");
      expect(text).not.toContain("()");
    });
  });

  it("renders nothing when catalog is read-only for non-admin users", () => {
    mockCatalogEditable = false;
    const { container } = render(<ModelCatalogStatusBar />);
    expect(container.firstChild).toBeNull();
  });
});
