import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { GeneratedFileCards } from "@/features/chat/messages/ChatMessageList";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

function image(path: string, id: string): MessageAttachment {
  return {
    type: "image",
    filename: path.split("/").pop(),
    url: `/files/workspace-items/ws_test/${id}`,
    mime_type: "image/png",
    generated: true,
    origin: "workspace",
    workspace_id: "ws_test",
    workspace_item_id: id,
    relative_path: path,
  };
}

const figure = image("outputs/chat/turn-a/figure.png", "wsi_a");
const other = image("outputs/chat/turn-a/other.png", "wsi_b");

describe("generated image cards", () => {
  it("leaves out an image the reply already embeds inline", async () => {
    render(
      <GeneratedFileCards
        attachments={[figure, other]}
        content="Here it is.\n\n![figure](outputs/chat/turn-a/figure.png)\n\nThe axis shows time."
      />,
    );
    expect(await screen.findByRole("img", { name: "other.png" })).toBeVisible();
    expect(screen.queryByRole("img", { name: "figure.png" })).toBeNull();
  });

  it("keeps every card when the reply does not embed the image", async () => {
    render(<GeneratedFileCards attachments={[figure, other]} content="No images here." />);
    expect(await screen.findAllByRole("img")).toHaveLength(2);
  });

  it("keeps the card when the reply only mentions the path in code", async () => {
    render(
      <GeneratedFileCards
        attachments={[figure]}
        content={"Saved to:\n\n```\n![figure](outputs/chat/turn-a/figure.png)\n```"}
      />,
    );
    expect(await screen.findByRole("img", { name: "figure.png" })).toBeVisible();
  });

  it("does not hide a non-image file the reply links", async () => {
    const report: MessageAttachment = {
      ...figure,
      type: "document",
      filename: "report.pdf",
      mime_type: "application/pdf",
      relative_path: "outputs/chat/turn-a/report.pdf",
      url: "/files/workspace-items/ws_test/wsi_c",
    };
    render(
      <GeneratedFileCards
        attachments={[report]}
        content="See [the report](outputs/chat/turn-a/report.pdf)."
      />,
    );
    expect(await screen.findByText(/report/i)).toBeVisible();
  });
});


it.each([
  "[Download](outputs/chat/turn-a/figure.png)",
  "Saved to outputs/chat/turn-a/figure.png",
  "`![figure](outputs/chat/turn-a/figure.png)`",
])("keeps the image preview when content only provides a link or example: %s", async (content) => {
  render(<GeneratedFileCards attachments={[figure]} content={content} />);
  expect(await screen.findByRole("img", { name: "figure.png" })).toBeVisible();
});

const overview: MessageAttachment = {
  type: "document",
  filename: "audio-overview.mp3",
  url: "/files/workspace-items/ws_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/wsi_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  mime_type: "audio/mpeg",
  generated: true,
  origin: "workspace",
};

describe("generated media and file cards", () => {
  it.each([
    ["audio-overview.mp3", "audio/mpeg"],
    ["recording.WAV", "application/octet-stream"],
    ["recording.m4a", undefined],
    ["recording.ogg", "application/ogg"],
  ])("renders %s with playback controls and retains Open", async (filename, mime_type) => {
    const attachment = { ...overview, filename, mime_type };
    const onOpen = vi.fn();
    render(<GeneratedFileCards attachments={[attachment]} content="" onOpen={onOpen} />);

    const player = await screen.findByLabelText(filename);
    expect(player.tagName).toBe("AUDIO");
    expect(player).toHaveAttribute("controls");
    expect(player).toHaveAttribute("src", `${attachment.url}?dt_workspace=`);
    fireEvent.click(screen.getByRole("link", { name: /open/i }));
    expect(onOpen).toHaveBeenCalledWith(attachment);
  });

  it.each([undefined, "Recording"])(
    "reads a WAV extension from the URL when the filename is %s",
    async (filename) => {
      render(<GeneratedFileCards attachments={[{
        ...overview,
        filename,
        mime_type: "application/octet-stream",
        url: "/files/outputs/recording.WAV?v=1#t=2",
      }]} content="" />);

      const player = await screen.findByLabelText(filename ?? "File");
      expect(player.tagName).toBe("AUDIO");
      expect(player).toHaveAttribute("controls");
      expect(player).toHaveAttribute("src", "/files/outputs/recording.WAV?v=1&dt_workspace=#t=2");
    },
  );

  it("reads the video extension from the URL path with the same rules", async () => {
    const { container } = render(<GeneratedFileCards attachments={[{
      ...overview,
      filename: undefined,
      mime_type: "application/octet-stream",
      url: "/files/outputs/clip.WEBM?v=1#t=2",
    }]} content="" />);

    expect(await screen.findByText("Open")).toBeVisible();
    expect(container.querySelector("video[controls]")).toHaveAttribute(
      "src", "/files/outputs/clip.WEBM?v=1&dt_workspace=#t=2",
    );
    expect(container.querySelector("audio")).toBeNull();
  });

  it.each(["application/pdf", "text/plain", "image/png", "video/webm"])(
    "keeps explicit %s ahead of an audio extension in the URL",
    async (mime_type) => {
      const { container } = render(<GeneratedFileCards attachments={[{
        ...overview,
        filename: undefined,
        mime_type,
        url: "/files/outputs/recording.WAV?v=1#t=2",
      }]} content="" />);

      expect(await screen.findByText("Open")).toBeVisible();
      expect(container.querySelector("audio")).toBeNull();
    },
  );

  it("keeps the video player and renders PDF and text as file cards", async () => {
    const files: MessageAttachment[] = [
      { ...overview, filename: "clip.webm", url: "/files/outputs/clip.webm", mime_type: "video/webm" },
      { ...overview, filename: "report.pdf", url: "/files/outputs/report.pdf", mime_type: "application/pdf" },
      { ...overview, filename: "notes.txt", url: "/files/outputs/notes.txt", mime_type: "text/plain" },
    ];
    const { container } = render(<GeneratedFileCards attachments={files} content="" />);

    expect(await screen.findByText("notes")).toBeVisible();
    expect(screen.getByText("report")).toBeVisible();
    expect(container.querySelectorAll("video[controls]")).toHaveLength(1);
    expect(container.querySelector("audio")).toBeNull();
  });

  it.each([undefined, "http://[bad", "//unexpected.test/audio.mp3"])(
    "shows a readable message without requesting an invalid audio source (%s)",
    async (url) => {
      const { container } = render(
        <GeneratedFileCards attachments={[{ ...overview, url }]} content="" />,
      );
      expect(await screen.findByRole("status")).toHaveTextContent("This audio couldn't be played.");
      expect(container.querySelector("audio")).toBeNull();
    },
  );

  it("falls back after a playback error and retries when the source changes", async () => {
    const onOpen = vi.fn();
    const attachment = { ...overview, id: "audio-card" };
    const { rerender } = render(
      <GeneratedFileCards attachments={[attachment]} content="" onOpen={onOpen} />,
    );
    fireEvent.error(await screen.findByLabelText(overview.filename!));

    expect(await screen.findByRole("status")).toHaveTextContent("This audio couldn't be played.");
    expect(screen.queryByLabelText(overview.filename!)).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: /open/i }));
    expect(onOpen).toHaveBeenCalledWith(attachment);

    rerender(
      <GeneratedFileCards
        attachments={[{ ...attachment, url: "/files/outputs/restored.mp3" }]}
        content=""
        onOpen={onOpen}
      />,
    );
    await waitFor(() => expect(screen.getByLabelText(overview.filename!)).toHaveAttribute(
      "src", "/files/outputs/restored.mp3?dt_workspace=",
    ));
    expect(screen.queryByRole("status")).toBeNull();
  });
});
