import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import VisualizeConfigPanel from "@/components/visualize/VisualizeConfigPanel";
import { DEFAULT_VISUALIZE_CONFIG } from "@/lib/visualize-types";
import type { VisualizerCatalogItem } from "@/lib/visualizers-api";

const api = vi.hoisted(() => ({
  listVisualizers: vi.fn(),
  installBundledVisualizer: vi.fn(),
  setVisualizerEnabled: vi.fn(),
  uninstallVisualizer: vi.fn(),
  importVisualizer: vi.fn(),
}));
vi.mock("@/lib/visualizers-api", () => api);

const fixture = vi.hoisted(() => ({
  t: (key: string, values?: Record<string, string>) =>
    key.replace(/\{\{(\w+)\}\}/g, (_, name) => values?.[name] ?? ""),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: fixture.t }) }));

const item = (
  id: string,
  display_name: string,
  overrides: Partial<VisualizerCatalogItem> = {},
): VisualizerCatalogItem => ({
  id,
  display_name,
  version: "1.0.0",
  description: "",
  render_target: "native",
  native_renderer: id,
  origin: "bundled",
  installed: true,
  enabled: true,
  uninstallable: true,
  agentic: true,
  ...overrides,
});

const panel = (render_mode = "auto") => (
  <VisualizeConfigPanel
    value={{ ...DEFAULT_VISUALIZE_CONFIG, render_mode }}
    onChange={vi.fn()}
  />
);

beforeEach(() => {
  for (const mock of Object.values(api)) mock.mockReset();
});
afterEach(() => {
  cleanup();
});

it("lists the enabled types when nothing is left to install or enable", async () => {
  api.listVisualizers.mockResolvedValue([
    item("svg", "SVG"),
    item("geogebra", "GeoGebra"),
  ]);
  render(panel("geogebra"));
  expect(await screen.findByText("Enabled: SVG, GeoGebra")).toBeInTheDocument();
  expect(screen.getByLabelText("Render Mode")).toHaveValue("geogebra");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("does not call the selected type unavailable before the catalog answers", async () => {
  let answer!: (items: VisualizerCatalogItem[]) => void;
  api.listVisualizers.mockReturnValue(
    new Promise((resolve) => {
      answer = resolve;
    }),
  );
  render(panel("geogebra"));
  expect(screen.getByText("Loading...")).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "GeoGebra" })).toBeInTheDocument();
  expect(screen.queryByText(/Unavailable/)).toBeNull();

  answer([item("svg", "SVG")]);
  expect(
    await screen.findByRole("option", { name: "geogebra (Unavailable)" }),
  ).toBeInTheDocument();
  expect(screen.queryByText("Loading...")).toBeNull();
});

it("reports a failed load and recovers on retry", async () => {
  api.listVisualizers
    .mockRejectedValueOnce(new Error("Request failed (500)"))
    .mockResolvedValueOnce([item("svg", "SVG")]);
  render(panel());
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Visualizer types could not be loaded. Request failed (500)",
  );
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Enabled: SVG")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(api.listVisualizers).toHaveBeenCalledTimes(2);
});

it("tells an empty catalog from one with everything disabled", async () => {
  api.listVisualizers.mockResolvedValueOnce([]);
  const view = render(panel());
  expect(
    await screen.findByText("No visualizer types were found."),
  ).toBeInTheDocument();
  view.unmount();

  api.listVisualizers.mockResolvedValueOnce([
    item("svg", "SVG", { enabled: false }),
  ]);
  render(panel());
  expect(
    await screen.findByText("No visualizer types are enabled."),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Enable SVG" })).toBeEnabled();
  // A disabled type must not come back as a built-in choice.
  expect(screen.queryByRole("option", { name: "SVG" })).toBeNull();
});

it("changes nothing when the section title is clicked", async () => {
  api.listVisualizers.mockResolvedValue([
    item("geogebra", "GeoGebra", { installed: false, enabled: false }),
  ]);
  render(panel());
  await screen.findByRole("button", { name: "+ GeoGebra" });
  fireEvent.click(screen.getByText("Visualizer Types"));
  await waitFor(() => expect(api.listVisualizers).toHaveBeenCalledTimes(1));
  expect(api.installBundledVisualizer).not.toHaveBeenCalled();
});
