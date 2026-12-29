import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import CreateKbModal from "@/components/knowledge/CreateKbModal";
import {
  DEFAULT_UPLOAD_POLICY,
  kbDetailSections,
  kbCanReindex,
  kbCanUploadDocuments,
} from "@/lib/knowledge-helpers";

const fixture = vi.hoisted(() => ({
  t: (key: string) => key,
  probe: vi.fn(async () => {}),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: fixture.t }) }));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({ options: [], refresh: vi.fn() }),
}));
vi.mock("@/features/knowledge/api/catalog", async (original) => ({
  ...(await original<typeof import("@/features/knowledge/api/catalog")>()),
  listMcpSources: async () => [
    { id: "account:notes", name: "Notes", catalog_entry: "notion" },
    { id: "account:wiki", name: "deepwiki", catalog_entry: "deepwiki" },
  ],
  probeMcp: fixture.probe,
}));

it("preselects the requested server and clears repository scope for Notion", async () => {
  const connect = vi.fn(async () => {});
  render(
    <CreateKbModal
      isOpen
      initialMode="link"
      initialSource="mcp"
      initialMcpId="account:wiki"
      providers={[]}
      uploadPolicy={DEFAULT_UPLOAD_POLICY}
      onCreate={vi.fn()}
      onClose={vi.fn()}
      onConnectLinkedFolder={vi.fn()}
      onConnectObsidian={vi.fn()}
      onConnectLightRagServer={vi.fn()}
      onConnectWeKnora={vi.fn()}
      onConnectMarginNote4={vi.fn()}
      onConnectIma={vi.fn()}
      onConnectMcp={connect}
    />,
  );
  const repo = await screen.findByPlaceholderText(
    "https://github.com/HKUDS/DeepTutor",
  );
  expect(
    screen.getByRole("option", { name: "DeepWiki (Personal)" }),
  ).toBeInTheDocument();
  expect(
    screen.getByText(/Enter a GitHub repository URL or owner\/repository/),
  ).toBeInTheDocument();
  fireEvent.change(screen.getByPlaceholderText("e.g. project-papers"), {
    target: { value: "Docs" },
  });
  const submit = screen.getByRole("button", { name: "Connect" });
  expect(submit).toBeDisabled();
  fireEvent.change(repo, {
    target: { value: "https://github.com/HKUDS/DeepTutor" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  await screen.findByText("Connected");
  expect(fixture.probe).toHaveBeenCalledWith({
    source: "account:wiki",
    repository: "https://github.com/HKUDS/DeepTutor",
  });
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: "account:notes" },
  });
  expect(repo).not.toBeInTheDocument();
  fireEvent.click(submit);
  await waitFor(() =>
    expect(connect).toHaveBeenCalledWith({
      name: "Docs",
      source: "account:notes",
      repository: "",
    }),
  );
});

it("hides local index actions for remote knowledge", () => {
  const kb = { name: "Wiki", metadata: { type: "mcp" } };
  expect(kbDetailSections(kb)).toEqual(["settings"]);
  expect(kbCanReindex(kb)).toBe(false);
  for (const status of ["ready", "error"]) {
    expect(kbCanUploadDocuments({ ...kb, status }, false)).toBe(false);
  }
});
