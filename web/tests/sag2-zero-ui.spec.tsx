import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import CreateKbModal from "@/components/knowledge/CreateKbModal";
import { DEFAULT_UPLOAD_POLICY } from "@/lib/knowledge-helpers";

const stableT = (key: string) => key;
const stableRefresh = vi.fn(async () => {});
const stableSetSelection = vi.fn();
const stableLlmOptions: never[] = [];
const stableEmbeddingOptions: never[] = [];
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: stableT }),
}));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({
    options: stableLlmOptions,
    activeDefault: null,
    loading: false,
    error: null,
    refresh: stableRefresh,
  }),
}));
vi.mock("@/hooks/useEmbeddingModels", () => ({
  useEmbeddingModels: () => ({
    selection: null,
    options: stableEmbeddingOptions,
    loading: false,
    error: null,
    setSelection: stableSetSelection,
  }),
}));

describe("CreateKbModal SAG2 Zero-UI default", () => {
  it("defaults to embedding-free SAG2 with engine picker folded into Advanced", async () => {
    const onCreate = vi.fn(async () => {});
    render(
      <CreateKbModal
        isOpen
        onClose={vi.fn()}
        providers={[
          {
            id: "llamaindex",
            name: "LlamaIndex",
            description: "Vector retrieval",
            configured: true,
          },
          {
            id: "sag2",
            name: "SAG2 (Embedding-Free)",
            description: "Zero-config FTS5 retrieval",
            configured: true,
          },
        ]}
        uploadPolicy={DEFAULT_UPLOAD_POLICY}
        onCreate={onCreate}
        onConnectLinkedFolder={vi.fn()}
        onConnectObsidian={vi.fn()}
        onConnectLightRagServer={vi.fn()}
        onConnectWeKnora={vi.fn()}
        onConnectMarginNote4={vi.fn()}
        onConnectIma={vi.fn()}
      />,
    );

    expect(screen.getByTestId("zero-ui-retrieval-banner")).toBeInTheDocument();
    expect(screen.queryByText("Index engine")).not.toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("e.g. project-papers"), {
      target: { value: "physics-notes" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(onCreate).toHaveBeenCalledTimes(1));
    expect(onCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "physics-notes",
        provider: "sag2",
        embeddingModel: undefined,
      }),
    );
  });

  it("reveals custom retrieval engines when clicking Advanced", () => {
    render(
      <CreateKbModal
        isOpen
        onClose={vi.fn()}
        providers={[
          {
            id: "llamaindex",
            name: "LlamaIndex",
            description: "Vector retrieval",
            configured: true,
          },
          {
            id: "sag2",
            name: "SAG2 (Embedding-Free)",
            description: "Zero-config FTS5 retrieval",
            configured: true,
          },
        ]}
        uploadPolicy={DEFAULT_UPLOAD_POLICY}
        onCreate={vi.fn(async () => {})}
        onConnectLinkedFolder={vi.fn()}
        onConnectObsidian={vi.fn()}
        onConnectLightRagServer={vi.fn()}
        onConnectWeKnora={vi.fn()}
        onConnectMarginNote4={vi.fn()}
        onConnectIma={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId("toggle-advanced-engine"));
    expect(screen.getByText("Index engine")).toBeInTheDocument();
    expect(screen.getByText("LlamaIndex")).toBeInTheDocument();
  });
});
