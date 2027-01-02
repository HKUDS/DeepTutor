import { act, fireEvent, render, screen } from "@testing-library/react";
import { FileText } from "lucide-react";
import { createRef, useRef } from "react";
import { expect, it, vi } from "vitest";

import SessionViewerPanel, {
  type SessionViewerPanelHandle,
} from "@/components/chat/home/SessionViewerPanel";
import ContextReferenceTree from "@/components/chat/home/ContextReferenceTree";
import { InlineFileCardProvider } from "@/components/common/InlineFileCard";
import SimpleMarkdownRenderer from "@/components/common/SimpleMarkdownRenderer";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { buildSessionActivity } from "@/lib/session-activity";

vi.mock("@/components/tasks/TaskPanelSection", () => ({
  default: () => null,
}));

initI18n("en");

function Conversation({
  markdown,
  onClose,
  attachments = [],
}: {
  markdown: string;
  onClose: () => void;
  attachments?: MessageAttachment[];
}) {
  const viewer = useRef<SessionViewerPanelHandle>(null);
  return (
    <>
      <InlineFileCardProvider
        attachments={attachments}
        onOpen={(attachment) => viewer.current?.openFileTab(attachment)}
      >
        <SimpleMarkdownRenderer content={markdown} />
      </InlineFileCardProvider>
      <SessionViewerPanel
        ref={viewer}
        open
        sessionId="session-files"
        activity={buildSessionActivity([])}
        onClose={onClose}
        onAutoOpen={() => {}}
      />
    </>
  );
}

it("keeps an explicit return to the conversation inside the Activity view", async () => {
  const onClose = vi.fn();

  render(
    <SessionViewerPanel
      open
      sessionId="session-a"
      activity={buildSessionActivity([])}
      onClose={onClose}
      onAutoOpen={() => {}}
    />,
  );

  const back = await screen.findByRole("button", { name: "Back to conversation" });
  expect(back).toBeVisible();
  expect(back.parentElement).toHaveClass("sticky", "top-0");

  fireEvent.click(back);
  expect(onClose).toHaveBeenCalledTimes(1);
});

it.each(["relative path", "absolute URL"])("opens a stale file from a %s and returns to the same conversation", async (form) => {
  const url = "/files/outputs/workspace/chat/session/turn/missing.md?dt_workspace=course";
  const href = form === "absolute URL" ? new URL(url, window.location.origin).href : url;
  const external = new URL(url, "https://example.org").href;
  let completeProbe!: (response: Response) => void;
  const probe = new Promise<Response>((resolve) => { completeProbe = resolve; });
  const fetch = vi.fn(() => probe);
  const onClose = vi.fn();
  vi.stubGlobal("fetch", fetch);

  try {
    render(<Conversation
      markdown={`[Meeting notes](${href}) [Draft notes](missing-draft.md) [External](${external})`}
      onClose={onClose}
    />);
    const file = screen.getByRole("link", { name: "Meeting notes" });
    expect(file).toHaveAttribute("data-chat-file-link");
    expect(file).toHaveAttribute("href", url);
    const externalLink = screen.getByRole("link", { name: "External" });
    expect(externalLink).toHaveAttribute("href", external);
    expect(externalLink).not.toHaveAttribute("data-chat-file-link");
    expect(fireEvent.click(file)).toBe(false);
    expect(await screen.findByRole("status", { name: /^Loading/ })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Download" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open in browser" })).not.toBeInTheDocument();
    completeProbe(new Response(null, { status: 404 }));
    expect(await screen.findByText("This file is unavailable.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Download" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open in browser" })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining(url), expect.objectContaining({ method: "HEAD" }));
    fireEvent.click(await screen.findByRole("button", { name: "Back to conversation" }));
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.queryByText("This file is unavailable.")).not.toBeInTheDocument();
    expect(file).toBeVisible();

    fetch.mockClear();
    const draft = screen.getByRole("link", { name: "Draft notes" });
    expect(draft).toHaveAttribute("href", "#chat-file-unavailable-missing-draft.md");
    expect(draft).toHaveAttribute("data-chat-file-link");
    expect(fireEvent.click(draft)).toBe(false);
    expect(await screen.findByText("This file is unavailable.")).toBeVisible();
    expect(fetch).not.toHaveBeenCalledWith(
      expect.stringContaining("missing-draft.md"),
      expect.anything(),
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each(["missing-archive.zip", "audio/missing.mp3?part=1#end"])(
  "opens a missing relative file in the viewer even when it cannot be previewed (%s)",
  async (href) => {
    const fetch = vi.fn(async () => Response.json([]));
    vi.stubGlobal("fetch", fetch);
    try {
      render(<Conversation markdown={`[File](${href}) [Guide](guide/getting-started) [Site](https://example.org/archive.zip)`} onClose={vi.fn()} />);
      expect(screen.getByRole("link", { name: "Guide" })).toHaveAttribute("href", "guide/getting-started");
      expect(screen.getByRole("link", { name: "Site" })).toHaveAttribute("href", "https://example.org/archive.zip");
      const file = screen.getByRole("link", { name: "File" });
      expect(file).toHaveAttribute("href", `#chat-file-unavailable-${encodeURIComponent(href)}`);
      expect(fireEvent.click(file)).toBe(false);
      expect(await screen.findByText("This file is unavailable.")).toBeVisible();
      expect(await screen.findByRole("button", { name: "Back to conversation" })).toBeVisible();
      expect(fetch).not.toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ method: "HEAD" }));
    } finally {
      vi.unstubAllGlobals();
    }
  },
);

it.each([true, false])("previews a direct snapshot link with metadata from the message when present (%s)", async (hasAttachment) => {
  const url = `/files/workspace-items/ws_${"a".repeat(32)}/wsi_${"b".repeat(32)}`;
  const filename = "快照照片";
  const attachments: MessageAttachment[] = hasAttachment
    ? [{ url, filename, mime_type: "image/png", type: "image", origin: "workspace" }]
    : [];
  const headers = new Headers();
  if (!hasAttachment) {
    headers.set("Content-Disposition", `inline; filename="photo"; filename*=UTF-8''${encodeURIComponent(filename)}`);
    headers.set("Content-Type", "image/png; example=1");
  }
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { headers })));
  try {
    render(<Conversation markdown={`[Snapshot](${url})`} attachments={attachments} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("link", { name: "Snapshot" }));
    expect(await screen.findByRole("img", { name: filename })).toHaveAttribute("src", expect.stringContaining(url));
    expect(screen.getByRole("button", { name: filename })).toBeVisible();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("download", filename);
    expect(screen.getByRole("button", { name: "Open in browser" })).toBeEnabled();
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each([
  ["a relative URL", 405],
  ["an absolute URL", 200],
])(
  "previews a knowledge-base PDF cited with %s without leaving chat",
  async (form, status) => {
    const url =
      "/api/knowledge-bases/history/files/textbooks/Ancient%20History.pdf?dt_workspace=course&resource_library=true#page=14";
    const href = form === "an absolute URL" ? new URL(url, window.location.origin).href : url;
    const external = new URL(url, "https://example.org").href;
    const onClose = vi.fn();
    const fetch = vi.fn(async () => new Response(null, { status }));
    vi.stubGlobal("fetch", fetch);

    try {
      await act(async () => {
        render(<Conversation
          markdown={`[Read the source](${href}) [External source](${external})`}
          onClose={onClose}
        />);
      });
      const source = screen.getByRole("link", { name: "Read the source" });
      expect(source).toHaveAttribute("href", url);
      expect(screen.getByRole("link", { name: "External source" })).toHaveAttribute("target", "_blank");
      expect(fireEvent.click(source)).toBe(false);

      const pdf = await screen.findByTitle("Ancient History.pdf");
      expect(pdf).toHaveAttribute("src", url);
      expect(fetch).toHaveBeenCalledWith(url, expect.objectContaining({ method: "HEAD" }));

      fireEvent.click(await screen.findByRole("button", { name: "Close viewer" }));
      expect(onClose).toHaveBeenCalledOnce();
      expect(source).toBeVisible();
    } finally {
      vi.unstubAllGlobals();
    }
  },
);

it("marks uploaded attachment rows as file links and keeps their preview callback", () => {
  const onOpen = vi.fn();
  const url = "/files/attachments/session/upload/notes.pdf";
  render(
    <ContextReferenceTree
      items={[{
        key: "upload",
        icon: FileText,
        kind: "PDF",
        label: "notes.pdf",
        attachment: { type: "document", filename: "notes.pdf", url },
        onClick: onOpen,
      }]}
      summaryNoun="attachments"
      direction="down"
    />,
  );
  const row = screen.getByRole("link", { name: "PDF notes.pdf" });
  expect(row.getAttribute("href")).toContain(url);
  expect(row).toHaveAttribute("data-chat-file-link");
  expect(fireEvent.click(row)).toBe(false);
  expect(onOpen).toHaveBeenCalledOnce();
});

it("distinguishes unsupported snapshots from unavailable files with the same name", async () => {
  const snapshotUrl = `/files/workspace-items/ws_${"a".repeat(32)}/wsi_${"b".repeat(32)}`;
  const missingUrl = "/files/outputs/session/missing/archive.zip";
  const outputUrl = "/files/outputs/session/generated/archive.zip";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(null, {
    status: url.includes(missingUrl) ? 404 : 200,
  })));

  try {
    render(<Conversation
      markdown={`[Stale archive](${missingUrl}) [Generated archive](${outputUrl}) [Published archive](${snapshotUrl})`}
      onClose={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("link", { name: "Stale archive" }));
    expect(await screen.findByText("This file is unavailable.")).toBeVisible();

    fireEvent.click(screen.getByRole("link", { name: "Generated archive" }));
    expect(await screen.findByText("Preview is not available for this file type.")).toBeVisible();
    const downloads = await screen.findAllByRole("link", { name: "Download" });
    expect(downloads.some((link) =>
      link.getAttribute("href")?.includes(outputUrl),
    )).toBe(true);

    fireEvent.click(screen.getByRole("link", { name: "Published archive" }));
    expect(await screen.findByText("Conversation snapshot")).toBeVisible();
    expect(screen.queryByText("This file is unavailable.")).not.toBeInTheDocument();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("opens a published video lesson in the existing script-isolated player", async () => {
  const url = "/files/outputs/user/video_lesson/turn/artifacts/lesson.html";
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })));

  try {
    render(<Conversation markdown={`[Lesson page](${url})`} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("link", { name: "Lesson page" }));
    const frame = await screen.findByTitle("lesson.html");
    expect(frame.getAttribute("src")).toContain(url);
    expect(frame).toHaveAttribute("sandbox", "allow-scripts");
  } finally {
    vi.unstubAllGlobals();
  }
});

it("distinguishes inline screenshots with the same name and size", async () => {
  const viewer = createRef<SessionViewerPanelHandle>();
  render(
    <SessionViewerPanel
      ref={viewer}
      open
      sessionId="inline-images"
      activity={buildSessionActivity([])}
      onClose={() => {}}
      onAutoOpen={() => {}}
    />,
  );
  const filename = "图片.png";
  const openImage = (base64: string, id?: string) => {
    act(() => viewer.current!.openFileTab({ type: "image", filename, mime_type: "image/png", base64, id }));
  };
  openImage("AAAA");
  const image = await screen.findByRole("img", { name: filename });
  expect(image).toHaveAttribute("src", "data:image/png;base64,AAAA");
  openImage("BBBB");
  expect(screen.getByRole("img", { name: filename })).toHaveAttribute("src", "data:image/png;base64,BBBB");
  openImage("AAAA");
  expect(screen.getByRole("img", { name: filename })).toHaveAttribute("src", "data:image/png;base64,AAAA");
  const tabs = () => screen.getAllByRole("button", { name: filename });
  expect(tabs()).toHaveLength(2);

  openImage("AAAA", "saved");
  openImage("BBBB", "saved");
  expect(tabs()).toHaveLength(3);

  fireEvent.click(screen.getAllByRole("button", { name: "Close tab" })[0]);
  expect(tabs()).toHaveLength(2);
  openImage("AAAA");
  expect(tabs()).toHaveLength(3);
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  expect(screen.queryByText("Recently closed")).toBeNull();
});
