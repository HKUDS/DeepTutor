import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import KnowledgeBaseDetail from "@/components/knowledge/KnowledgeBaseDetail";
import {
  DEFAULT_UPLOAD_POLICY,
  type KnowledgeBase,
} from "@/lib/knowledge-helpers";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/knowledge/KbFilesTab", () => ({
  default: () => <div>File browser</div>,
}));
vi.mock("@/components/knowledge/KbDocumentsSection", () => ({
  default: () => <div>Upload form</div>,
}));
vi.mock("@/components/knowledge/KbIndexVersionsSection", () => ({
  default: () => <div>Stored versions</div>,
}));
vi.mock("@/components/knowledge/KbSettingsSection", () => ({
  default: () => null,
}));
const lists = vi.hoisted(() => ({
  github: vi.fn(async () => [{ id: "repo", repo: "owner/docs", enabled: true }]),
  web: vi.fn(async () => [{ id: "site", url: "https://example.org", enabled: true }]),
}));
vi.mock("@/features/knowledge/api/sources", () => ({
  listGitHubSources: lists.github,
  listWebSources: lists.web,
  listWebSourceSyncJobs: async () => [],
}));
vi.mock("@/components/knowledge/KbMarginNoteDevicesSection", () => ({
  default: () => null,
}));

afterEach(cleanup);
beforeEach(() => {
  HTMLElement.prototype.scrollTo = vi.fn();
});
const kb = {
  name: "papers",
  is_default: false,
  status: "processing",
  statistics: { raw_documents: 1 },
  progress: {
    stage: "processing_documents",
    task_id: "kb_init_test",
    message: "Parsing textbook.pdf",
    progress_percent: 35,
  },
} as KnowledgeBase;
const actions = {
  onCreate: vi.fn(),
  onUpload: vi.fn(),
  onLinkFolder: vi.fn(),
  onUnlinkFolder: vi.fn(),
  onSyncFolder: vi.fn(),
  onReindex: vi.fn(),
  onUpdatePendingIndexingPolicy: vi.fn(),
  onRetry: vi.fn(),
  onSetDefault: vi.fn(),
  onDelete: vi.fn(),
  onClearHistory: vi.fn(),
};

it("shows live detailed logs on the default Files tab and keeps them visible when switching tabs", () => {
  render(
    <KnowledgeBaseDetail
      kb={kb}
      task={{
        taskId: "kb_init_test",
        kind: "create",
        label: "Create papers",
        logs: ["Extracted 12 pages from textbook.pdf"],
        executing: true,
        error: null,
      }}
      history={[]}
      uploadPolicy={DEFAULT_UPLOAD_POLICY}
      {...actions}
    />,
  );
  expect(screen.getByText("File browser")).toBeVisible();
  expect(
    screen.getByText("Extracted 12 pages from textbook.pdf"),
  ).toBeVisible();
  expect(screen.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    "35",
  );
  fireEvent.click(screen.getByRole("button", { name: "Index versions" }));
  expect(screen.getByText("Stored versions")).toBeVisible();
  expect(
    screen.getByText("Extracted 12 pages from textbook.pdf"),
  ).toBeVisible();
  expect(screen.getAllByRole("region", { name: "Process Logs" })).toHaveLength(
    1,
  );
});

it("shows current processing progress before its detailed log stream reconnects", () => {
  render(
    <KnowledgeBaseDetail
      kb={kb}
      history={[]}
      uploadPolicy={DEFAULT_UPLOAD_POLICY}
      {...actions}
    />,
  );
  expect(screen.getByText("Parsing textbook.pdf")).toBeVisible();
  expect(screen.getByRole("region", { name: "Process Logs" })).toBeVisible();
});

it.each([
  { current: 0, total: 0, progress_percent: 0 },
  { current: 0, total: 0, percent: 0 },
  {},
])(
  "distinguishes unknown phase progress %j from a measured zero",
  (snapshot) => {
    const detail = (counts: KnowledgeBase["progress"]) => (
      <KnowledgeBaseDetail
        kb={{
          ...kb,
          progress: {
            stage: "processing_documents",
            message: "Scanning documents",
            ...counts,
          },
        }}
        history={[]}
        uploadPolicy={DEFAULT_UPLOAD_POLICY}
        {...actions}
      />
    );
    const { rerender } = render(detail(snapshot));
    const bar = screen.getByRole("progressbar");
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(screen.getByText("Phase progress is indeterminate.")).toBeVisible();
    expect(screen.queryByText(/Current phase: 0%/)).toBeNull();

    rerender(detail({ current: 0, total: 20, progress_percent: 0 }));
    expect(bar).toHaveAttribute("aria-valuenow", "0");
    expect(screen.getByText("Current phase: 0%")).toBeVisible();
    rerender(detail({ current: 1, total: 20 }));
    expect(bar).toHaveAttribute("aria-valuenow", "5");
    expect(screen.getByText("Current phase: 5%")).toBeVisible();
  },
);

it("does not show a log panel for an idle KB with no local task", () => {
  render(
    <KnowledgeBaseDetail
      kb={{ ...kb, status: "ready" }}
      history={[]}
      uploadPolicy={DEFAULT_UPLOAD_POLICY}
      {...actions}
    />,
  );
  expect(screen.queryByRole("region", { name: "Process Logs" })).toBeNull();
});

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

it.each(["github", "web"] as const)("shows one live bar and refreshes %s after sync", async (kind) => {
  const taskId = `kb_sync_${kind}_1`;
  const sync = vi.fn(async () => {});
  const detail = (executing?: boolean) => (
    <KnowledgeBaseDetail
      {...actions}
      onSyncSources={sync}
      history={[]}
      uploadPolicy={DEFAULT_UPLOAD_POLICY}
      kb={{
        ...kb,
        status: executing ? "processing" : "ready",
        progress: {
          task_id: taskId,
          stage: executing ? "processing_documents" : "completed",
          progress_percent: executing ? 42 : 100,
          message: executing ? "Fetching docs" : "Sync finished",
          results: executing ? [] : [{ source_id: "failed", source: "other", ok: false, error: "Offline" }],
        },
      }}
      task={executing === undefined ? undefined : {
        taskId, kind: "sync", label: kind, logs: ["Starting sync"], executing, error: null,
      }}
    />
  );
  const view = render(detail());
  fireEvent.click(screen.getByRole("button", { name: kind === "github" ? "GitHub" : "Web" }));
  fireEvent.click(await screen.findByRole("button", { name: "Sync now" }));
  expect(sync).toHaveBeenCalledWith("papers", kind);
  view.rerender(detail(true));
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "42");
  expect(screen.getByRole("button", { name: "Syncing…" })).toBeDisabled();
  expect(screen.getByText("Fetching docs")).toBeVisible();
  const calls = lists[kind].mock.calls.length;
  view.rerender(detail(false));
  expect(await screen.findByText("other: Offline")).toBeVisible();
  expect(lists[kind].mock.calls.length).toBeGreaterThan(calls);
  expect(screen.queryByRole("progressbar")).toBeNull();
});

const settled = (progress: KnowledgeBase["progress"], error: string | null = null) => (
  <KnowledgeBaseDetail
    {...actions}
    kb={{ ...kb, status: "ready", progress: { stage: "completed", task_id: "up", ...progress } }}
    task={{ taskId: "up", kind: "upload", label: "Upload", logs: ["Indexed 1 file(s)"], executing: false, error }}
    history={[]}
    uploadPolicy={DEFAULT_UPLOAD_POLICY}
  />
);

it("announces a finished upload above the folded log and leads to the files", () => {
  render(settled({ index_changed: true, message: "Successfully processed 1 files!" }));
  fireEvent.click(screen.getByRole("button", { name: "Add documents" }));
  const outcome = screen.getByRole("status");
  expect(outcome).toHaveTextContent("Indexing complete");
  expect(outcome).toHaveTextContent("Successfully processed 1 files!");
  expect(screen.getByText("Indexed 1 file(s)").closest("details")).not.toHaveAttribute("open");
  fireEvent.click(screen.getByRole("button", { name: "View files" }));
  expect(screen.getByText("File browser")).toBeVisible();
  expect(screen.queryByRole("button", { name: "View files" })).toBeNull();
});

it.each([
  ["nothing new", { index_changed: false, message: "No new files to process" }],
  ["a failed source", { index_changed: true, message: "Sync finished", results: [{ source_id: "a", source: "a", ok: false }] }],
  ["another task's snapshot", { task_id: "older", index_changed: true, message: "Old result" }],
])("does not claim indexing succeeded after %s", (_name, progress) => {
  render(settled(progress));
  expect(screen.getByRole("status")).toHaveTextContent("Task finished");
  expect(screen.queryByText("Indexing complete")).toBeNull();
  expect(screen.queryByText("Old result")).toBeNull();
});

it("keeps the log open and shows the error when a task fails", () => {
  render(settled({ stage: "error", index_changed: true }, "Indexed 1/2 file(s); 1 failed"));
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("1 failed");
  expect(screen.getByText("Indexed 1 file(s)").closest("details")).toHaveAttribute("open");
});
