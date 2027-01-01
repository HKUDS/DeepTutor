import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import KbGitHubSourcesSection from "@/components/knowledge/KbGitHubSourcesSection";
import KbWebSourcesSection from "@/components/knowledge/KbWebSourcesSection";
import KbZoteroSourcesSection from "@/components/knowledge/KbZoteroSourcesSection";
import {
  addWebSource as sendWebSource,
  readErrorDetail,
} from "@/features/knowledge/api/client";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";
import {
  isGitHubRepo,
  isZoteroLibraryId,
  parseCrawlDepth,
} from "@/lib/source-input";

const api = vi.hoisted(() => ({
  listGitHubSources: vi.fn(),
  addGitHubSource: vi.fn(),
  removeGitHubSource: vi.fn(),
  listWebSources: vi.fn(),
  listWebSourceSyncJobs: vi.fn(),
  addWebSource: vi.fn(),
  removeWebSource: vi.fn(),
  listZoteroSources: vi.fn(),
  getZoteroConfig: vi.fn(),
  listZoteroCollections: vi.fn(),
  addZoteroSource: vi.fn(),
  removeZoteroSource: vi.fn(),
}));

vi.mock("@/features/knowledge/api/sources", () => api);

const i18n = vi.hoisted(() => ({
  t: (key: string, values: Record<string, unknown> = {}) =>
    key.replace(/{{(\w+)}}/g, (_, name) => String(values[name])),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => i18n }));

const props = { kbName: "kb", onSyncSources: async () => {} };
const REPO_ERROR =
  "Enter a repository as owner/name, such as HKUDS/DeepTutor, or its GitHub URL.";
const DEPTH_ERROR = "Enter a whole number from 1 to 5.";
const LIBRARY_ERROR =
  "The Library ID can only contain digits. A username or group name does not work here.";
const IMPACT = /Files already imported stay in this knowledge base/;

const synced = {
  enabled: true,
  last_synced_at: "",
  last_sync_status: "pending",
  last_sync_error: null,
  added_at: "",
};
const github = {
  ...synced,
  id: "gh-1",
  repo: "owner/docs",
  branch: "main",
  path: "",
  glob: "*.md",
  files_synced: 2,
};
const web = {
  ...synced,
  id: "web-1",
  url: "https://example.invalid/docs/",
  max_depth: 3,
  max_pages: 200,
  auto_sync_enabled: true,
  sync_interval_hours: 24,
  page_count: 2,
};
const zotero = {
  ...synced,
  id: "zot-1",
  library_type: "user",
  library_id: "12345",
  collection_key: "",
  collection_name: "",
  last_synced_version: 0,
  files_synced: 2,
};

beforeEach(() => {
  for (const mock of Object.values(api)) mock.mockReset();
  api.listGitHubSources.mockResolvedValue([]);
  api.listWebSources.mockResolvedValue([]);
  api.listWebSourceSyncJobs.mockResolvedValue([]);
  api.listZoteroSources.mockResolvedValue([]);
  api.getZoteroConfig.mockResolvedValue({
    user_id: "",
    api_key_set: false,
    configured: false,
  });
});

const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const openForm = async () =>
  fireEvent.click(await screen.findByRole("button", { name: "Add source" }));

it.each([
  ["1", 1],
  ["5", 5],
  [" 3 ", 3],
  ["0", null],
  ["6", null],
  ["10", null],
  ["-1", null],
  ["2.5", null],
  ["1e0", null],
  ["", null],
])("parses crawl depth %j as %j", (value, expected) => {
  expect(parseCrawlDepth(value)).toBe(expected);
});

it.each([
  ["HKUDS/DeepTutor", true],
  ["owner/name.js", true],
  ["https://github.com/owner/name", true],
  ["https://github.com/owner/name.git", true],
  ["github.com/owner/name/", true],
  ["not-a-repo", false],
  ["owner/", false],
  ["owner/..", false],
  ["owner/name/tree/main", false],
  ["https://gitlab.com/owner/name", false],
  ["owner/na me", false],
])("checks repository %j", (value, expected) => {
  expect(isGitHubRepo(value)).toBe(expected);
});

it.each([
  ["12345", true],
  [" 12345 ", true],
  ["abc", false],
  ["12-3", false],
  ["", false],
])("checks Zotero library ID %j", (value, expected) => {
  expect(isZoteroLibraryId(value)).toBe(expected);
});

it.each([
  [{ detail: "Plain text" }, "Plain text"],
  [
    {
      detail: [
        {
          type: "less_than_equal",
          loc: ["body", "max_depth"],
          msg: "Input should be less than or equal to 5",
        },
        { loc: ["body"], msg: "Field required" },
      ],
    },
    "max_depth: Input should be less than or equal to 5; Field required",
  ],
  [{ detail: { code: "busy", message: "Try later" } }, "Try later"],
  [{ detail: { code: "busy" } }, "Fallback"],
  [{ detail: [{}] }, "Fallback"],
  [{}, "Fallback"],
])("reads the error detail of %j", async (body, expected) => {
  const response = new Response(JSON.stringify(body), { status: 422 });
  expect(await readErrorDetail(response, "Fallback")).toBe(expected);
});

it("explains a malformed repository without sending it", async () => {
  render(<KbGitHubSourcesSection {...props} />);
  await openForm();
  type(/^Repo/, "not-a-repo");
  click("Add");

  const input = screen.getByLabelText(/^Repo/);
  expect(screen.getByRole("alert")).toHaveTextContent(REPO_ERROR);
  expect(input).toHaveFocus();
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveAccessibleDescription(REPO_ERROR);
  expect(api.addGitHubSource).not.toHaveBeenCalled();

  type(/^Repo/, "owner/docs");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  click("Add");
  await waitFor(() =>
    expect(api.addGitHubSource).toHaveBeenCalledWith("kb", {
      repo: "owner/docs",
      branch: "main",
      path: "",
      glob: "*.md",
    }),
  );
});

it.each(["0", "10", ""])(
  "keeps depth %j as typed and asks for one in range",
  async (value) => {
    render(<KbWebSourcesSection {...props} />);
    await openForm();
    const depth = screen.getByLabelText("Max crawl depth");
    expect(depth).toHaveAccessibleDescription(/^1 to 5\./);

    type(/^Documentation URL/, "https://example.invalid/");
    type(/^Max crawl depth/, value);
    expect((depth as HTMLInputElement).value).toBe(value);
    click("Add");

    expect(screen.getByRole("alert")).toHaveTextContent(DEPTH_ERROR);
    expect(depth).toHaveFocus();
    expect((depth as HTMLInputElement).value).toBe(value);
    expect(api.addWebSource).not.toHaveBeenCalled();

    type(/^Max crawl depth/, "5");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    click("Add");
    await waitFor(() =>
      expect(api.addWebSource).toHaveBeenCalledWith("kb", {
        url: "https://example.invalid/",
        max_depth: 5,
      }),
    );
  },
);

it("drops a rejected web source's error on edit and on cancel", async () => {
  const message = "Web source URL must be an absolute http(s) URL";
  api.addWebSource.mockRejectedValue(new Error(message));
  render(<KbWebSourcesSection {...props} />);
  await openForm();

  type(/^Documentation URL/, "not a url");
  click("Add");
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  type(/^Documentation URL/, "https://example.invalid/");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();

  click("Add");
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  click("Cancel");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  click("Add source");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("submits the form from a field, as Enter does", async () => {
  render(<KbWebSourcesSection {...props} />);
  await openForm();
  type(/^Documentation URL/, "https://example.invalid/");
  const form = screen.getByLabelText(/^Documentation URL/).closest("form")!;
  expect(screen.getByRole("button", { name: "Add" })).toHaveAttribute(
    "type",
    "submit",
  );
  fireEvent.submit(form);
  await waitFor(() => expect(api.addWebSource).toHaveBeenCalledTimes(1));
});

it("checks a Zotero library ID before adding or loading collections", async () => {
  render(<KbZoteroSourcesSection {...props} />);
  await openForm();
  type(/^Library ID/, "abc");

  for (const action of ["Add", "Load collections"]) {
    click(action);
    expect(screen.getByRole("alert")).toHaveTextContent(LIBRARY_ERROR);
  }
  expect(screen.getByLabelText(/^Library ID/)).toHaveFocus();
  expect(api.addZoteroSource).not.toHaveBeenCalled();
  expect(api.listZoteroCollections).not.toHaveBeenCalled();

  type(/^Library ID/, "12345");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  click("Add");
  await waitFor(() =>
    expect(api.addZoteroSource).toHaveBeenCalledWith(
      "kb",
      expect.objectContaining({ library_type: "user", library_id: "12345" }),
    ),
  );
});

it("still allows an empty Zotero library ID when a default is saved", async () => {
  api.getZoteroConfig.mockResolvedValue({
    user_id: "777",
    api_key_set: false,
    configured: true,
  });
  render(<KbZoteroSourcesSection {...props} />);
  await openForm();
  click("Add");
  await waitFor(() =>
    expect(api.addZoteroSource).toHaveBeenCalledWith(
      "kb",
      expect.objectContaining({ library_id: "" }),
    ),
  );
});

it.each([
  ["GitHub", KbGitHubSourcesSection, api.listGitHubSources, api.removeGitHubSource, github, "owner/docs@main"],
  ["web", KbWebSourcesSection, api.listWebSources, api.removeWebSource, web, web.url],
  ["Zotero", KbZoteroSourcesSection, api.listZoteroSources, api.removeZoteroSource, zotero, "user/12345"],
] as const)(
  "confirms removing a %s source and says what stays",
  async (_kind, Section, list, remove, source, name) => {
    list.mockResolvedValue([source]);
    render(<Section {...props} />);
    const trash = await screen.findByRole("button", { name: "Remove source" });
    act(() => trash.focus());
    fireEvent.click(trash);

    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent(name);
    expect(dialog).toHaveTextContent(IMPACT);
    expect(remove).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(trash).toHaveFocus();
    expect(remove).not.toHaveBeenCalled();

    // A failure keeps the dialog open to explain itself and allow a retry.
    remove.mockRejectedValueOnce(new Error("Server unavailable"));
    fireEvent.click(trash);
    click("Remove");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Server unavailable",
    );

    remove.mockResolvedValueOnce(undefined);
    list.mockResolvedValue([]);
    click("Remove");
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(remove).toHaveBeenLastCalledWith("kb", source.id);
    expect(
      screen.queryByRole("button", { name: "Remove source" }),
    ).not.toBeInTheDocument();
  },
);

const detail = JSON.stringify({ detail: "Knowledge source operation failed" });

it.each([
  ["a lost connection", () => Promise.reject(new TypeError("Failed to fetch")), true],
  ["a 500 with a detail", async () => new Response(detail, { status: 500 }), true],
  ["a proxy's plain 502", async () => new Response("Bad gateway", { status: 502 }), true],
  ["a success cut short", async () => new Response('{"id": "we'), true],
  ["a refusal", async () => new Response(detail, { status: 409 }), false],
] as const)("tells whether %s leaves the result open", async (_name, answer, open) => {
  const send = vi.fn(answer);
  vi.stubGlobal("fetch", send);
  try {
    const error = await sendWebSource("kb", { url: web.url }).catch(
      (err: unknown) => err,
    );
    expect(error).toBeInstanceOf(Error);
    expect(error instanceof OutcomeUnknownError).toBe(open);
    expect(send).toHaveBeenCalledTimes(1);
  } finally {
    vi.unstubAllGlobals();
  }
});

const addDocsRepo = async () => {
  await openForm();
  type(/^Repo/, "https://github.com/owner/docs.git");
  await act(async () => {
    click("Add");
  });
};

it("finds a source whose add was never answered, without adding it again", async () => {
  api.addGitHubSource.mockRejectedValue(new OutcomeUnknownError());
  render(<KbGitHubSourcesSection {...props} />);
  await openForm();
  type(/^Repo/, "https://github.com/owner/docs.git");
  api.listGitHubSources.mockResolvedValue([github]);
  click("Add");

  expect(
    await screen.findByText("owner/docs@main is now in the source list."),
  ).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await waitFor(() =>
    expect(screen.queryByLabelText(/^Repo/)).not.toBeInTheDocument(),
  );
  expect(api.addGitHubSource).toHaveBeenCalledTimes(1);
});

it.each([
  ["empty", () => Promise.resolve([]), "The source list came back empty, so this is still unconfirmed."],
  ["unreadable", () => Promise.reject(new Error("offline")), "The source list couldn't be loaded, so this is still unconfirmed."],
  [
    "without it",
    () => Promise.resolve([{ ...github, id: "gh-2", repo: "owner/other" }]),
    "The source list doesn't show the change yet. Check again before retrying.",
  ],
] as const)(
  "keeps an unanswered add unconfirmed when the list is %s",
  async (_name, answer, hint) => {
    api.addGitHubSource.mockRejectedValue(new OutcomeUnknownError());
    render(<KbGitHubSourcesSection {...props} />);
    await openForm();
    type(/^Repo/, "owner/docs");
    api.listGitHubSources.mockImplementation(answer);
    click("Add");

    expect(await screen.findByText(hint)).toBeInTheDocument();
    expect(
      screen.getByText(
        "Couldn't confirm whether owner/docs@main was added. It may still go through.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/^Repo/)).toHaveValue("owner/docs");

    api.listGitHubSources.mockImplementation(async () => [github]);
    click("Check again");
    expect(
      await screen.findByText("owner/docs@main is now in the source list."),
    ).toBeInTheDocument();
    expect(api.addGitHubSource).toHaveBeenCalledTimes(1);
  },
);

it("says when a source was already listed with other settings", async () => {
  api.listGitHubSources.mockResolvedValue([{ ...github, glob: "*.py" }]);
  render(<KbGitHubSourcesSection {...props} />);
  await addDocsRepo();
  expect(
    await screen.findByText(
      /^owner\/docs@main is in the source list with different settings\./,
    ),
  ).toBeInTheDocument();
});

it("does not take an empty list as proof of a removal", async () => {
  api.listWebSources.mockResolvedValue([web]);
  api.removeWebSource.mockRejectedValue(new OutcomeUnknownError());
  render(<KbWebSourcesSection {...props} />);
  fireEvent.click(await screen.findByRole("button", { name: "Remove source" }));
  api.listWebSources.mockResolvedValue([]);
  click("Remove");

  expect(
    await screen.findByText(
      "The source list came back empty, so this is still unconfirmed.",
    ),
  ).toBeInTheDocument();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

  api.listWebSources.mockResolvedValue([{ ...web, id: "web-2", url: "https://other.invalid/" }]);
  click("Check again");
  expect(
    await screen.findByText(`${web.url} is no longer in the source list.`),
  ).toBeInTheDocument();
  expect(api.removeWebSource).toHaveBeenCalledTimes(1);
});

it("reloads the knowledge base after an unanswered sync, but not offline", async () => {
  const onSyncSources = vi.fn().mockRejectedValue(new OutcomeUnknownError());
  const onReload = vi.fn(async () => {});
  api.listZoteroSources.mockResolvedValue([zotero]);
  render(
    <KbZoteroSourcesSection
      kbName="kb"
      onSyncSources={onSyncSources}
      onReload={onReload}
    />,
  );
  const sync = await screen.findByRole("button", { name: "Sync now" });
  api.listZoteroSources.mockRejectedValue(new Error("offline"));
  fireEvent.click(sync);
  expect(
    await screen.findByText(
      "The source list couldn't be loaded, so this is still unconfirmed.",
    ),
  ).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(onReload).not.toHaveBeenCalled();

  api.listZoteroSources.mockResolvedValue([
    { ...zotero, last_synced_at: "2026-01-01T00:00:00" },
  ]);
  click("Check again");
  expect(
    await screen.findByText("The source list shows a newer sync."),
  ).toBeInTheDocument();
  await waitFor(() => expect(onReload).toHaveBeenCalledTimes(1));
  expect(onSyncSources).toHaveBeenCalledTimes(1);
});
