import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CreateKbModal from "@/components/knowledge/CreateKbModal";
import { DEFAULT_UPLOAD_POLICY } from "@/lib/knowledge-helpers";

const fixture = vi.hoisted(() => ({ t: (key: string) => key, config: vi.fn(), refresh: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: fixture.t }) }));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({ options: [], refresh: fixture.refresh }),
}));
vi.mock("@/features/knowledge/api/engines", async (original) => ({
  ...(await original<typeof import("@/features/knowledge/api/engines")>()),
  getLlamaIndexConfig: fixture.config,
  getEngineModelOptions: async () => ({
    embedding: {
      active: { profile_id: "p", model_id: "m" },
      options: [{ profile_id: "p", model_id: "m", label: "qwen", profile_name: "P" }],
    },
  }),
}));

const engines = [
  { id: "llamaindex", name: "LlamaIndex", description: "Vector", linkable: true },
  { id: "pageindex", name: "PageIndex", description: "Cloud" },
];
const config = { retrieval_profile: "hybrid", top_k: 5, chunk_size: 512, chunk_overlap: 50 };
const modal = (props: Partial<React.ComponentProps<typeof CreateKbModal>> = {}) => (
  <CreateKbModal
    isOpen
    onClose={vi.fn()}
    providers={engines}
    uploadPolicy={DEFAULT_UPLOAD_POLICY}
    onCreate={vi.fn()}
    onConnectLinkedFolder={vi.fn()}
    onConnectObsidian={vi.fn()}
    onConnectLightRagServer={vi.fn()}
    onConnectWeKnora={vi.fn()}
    onConnectMarginNote4={vi.fn()}
    onConnectIma={vi.fn()}
    {...props}
  />
);

beforeEach(() => {
  fixture.config.mockReset().mockResolvedValue(config);
});
afterEach(cleanup);

it("holds back the engine-dependent fields until the engine list arrives", async () => {
  const view = render(modal({ providers: [], providersLoading: true }));
  const name = screen.getByPlaceholderText("e.g. project-papers");
  fireEvent.change(name, { target: { value: "notes" } });
  expect(screen.getByRole("status", { name: "Loading..." })).toHaveAttribute("aria-busy", "true");
  expect(screen.queryByLabelText("Embedding model")).toBeNull();
  expect(screen.queryByText("Initial documents")).toBeNull();
  expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();

  view.rerender(modal());
  expect(screen.queryByRole("status", { name: "Loading..." })).toBeNull();
  expect(screen.getByRole("button", { name: /LlamaIndex/ })).toBeVisible();
  expect(screen.getByLabelText("Embedding model")).toBeVisible();
  expect(name).toHaveValue("notes");
  await waitFor(() => expect(screen.getByRole("button", { name: "Create" })).toBeEnabled());
});

it("selects an engine the server offers once the list arrives", () => {
  const view = render(modal({ providers: [], providersLoading: true, initialMode: "link" }));
  view.rerender(modal({ initialMode: "link" }));
  expect(screen.getByText("Folder path")).toBeVisible();
});

it("opens a preset link source without waiting for the engine list", () => {
  render(
    modal({ providers: [], providersLoading: true, initialMode: "link", initialSource: "obsidian" }),
  );
  expect(screen.getByText("Vault path")).toBeVisible();
});

it("keeps the engine defaults on screen while they refresh", async () => {
  render(modal());
  await screen.findByText("Results per query: 5");
  let finish = (_: typeof config) => {};
  fixture.config.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  fireEvent(window, new Event("focus"));
  await waitFor(() => expect(fixture.config).toHaveBeenCalledTimes(2));
  expect(screen.getByText("Results per query: 5")).toBeVisible();
  finish({ ...config, top_k: 9 });
  await screen.findByText("Results per query: 9");
});
