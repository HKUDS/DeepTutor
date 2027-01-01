import { act, fireEvent, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SessionViewerPanel, {
  type SessionViewerPanelHandle,
} from "@/components/chat/home/SessionViewerPanel";
import FilePreviewDrawer from "@/components/chat/preview/FilePreviewDrawer";
import AudioPreview from "@/components/chat/preview/previewers/AudioPreview";
import { QuizFollowupProvider } from "@/context/QuizFollowupContext";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { buildSessionActivity } from "@/lib/session-activity";

vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/components/tasks/TaskPanelSection", () => ({ default: () => null }));
vi.mock("@/hooks/usePartnerRoster", () => ({
  usePartnerRoster: () => ({ partners: [], loading: false, error: false }),
}));
vi.mock("@/hooks/usePartnerGroups", () => ({
  usePartnerGroups: () => ({ groups: [], loading: false, error: false }),
}));
vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  listSessionThreads: vi.fn(async () => []),
}));

initI18n("en");

const FAILED = "This audio couldn't be played.";
const generated: MessageAttachment = {
  type: "document",
  filename: "listening.mp3",
  url: "/files/workspace-items/ws_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/wsi_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  mime_type: "audio/mpeg",
  generated: true,
  origin: "workspace",
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

async function openGenerated(attachment: MessageAttachment) {
  const ref = createRef<SessionViewerPanelHandle>();
  render(
    <QuizFollowupProvider>
      <SessionViewerPanel
        ref={ref}
        open
        sessionId="session-a"
        sessionKey="session-a"
        activity={buildSessionActivity([])}
        onClose={() => {}}
        onAutoOpen={() => {}}
      />
    </QuizFollowupProvider>,
  );
  await screen.findByRole("dialog");
  await act(async () => ref.current!.openFileTab(attachment));
}

describe("generated audio in the viewer drawer", () => {
  it("plays the attachment and keeps Download when playback fails", async () => {
    await openGenerated(generated);

    const player = await screen.findByLabelText("listening.mp3", { selector: "audio" });
    expect(player).toHaveAttribute("controls");
    expect(player.getAttribute("src")).toContain(generated.url);
    expect(screen.getByRole("link", { name: "Download" })).toBeVisible();

    fireEvent.error(player);

    expect(await screen.findByText(FAILED)).toBeVisible();
    expect(document.querySelector("audio")).toBeNull();
    const download = screen.getByRole("link", { name: "Download" });
    expect(download).toBeVisible();
    expect(download).toHaveAttribute("download", "listening.mp3");
    expect(download.getAttribute("href")).toContain(generated.url);
  });

  it("recognises audio from the URL when the filename and MIME type don't say", async () => {
    await openGenerated({
      ...generated,
      filename: undefined,
      mime_type: "application/octet-stream",
      url: "/files/outputs/recording.WAV",
    });

    await vi.waitFor(() =>
      expect(document.querySelector("audio[controls]")?.getAttribute("src")).toContain(
        "/files/outputs/recording.WAV",
      ),
    );
  });
});

it("plays audio in the attachment drawer and keeps Download when playback fails", async () => {
  render(
    <FilePreviewDrawer
      open
      source={{ filename: "memo.wav", mimeType: "audio/wav", base64: "UklGRg==" }}
      onClose={() => {}}
    />,
  );

  const player = await screen.findByLabelText("memo.wav", { selector: "audio" });
  expect(player).toHaveAttribute("src", "data:audio/wav;base64,UklGRg==");
  fireEvent.error(player);

  expect(await screen.findByText(FAILED)).toBeVisible();
  expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("download", "memo.wav");
});

it("retries playback when the same preview switches to another file", () => {
  const { rerender } = render(<AudioPreview url="/a.mp3" filename="a.mp3" />);
  fireEvent.error(screen.getByLabelText("a.mp3"));
  expect(screen.getByText(FAILED)).toBeVisible();

  rerender(<AudioPreview url="/b.mp3" filename="b.mp3" />);
  expect(screen.getByLabelText("b.mp3")).toHaveAttribute("src", "/b.mp3");
  expect(screen.queryByText(FAILED)).toBeNull();
});
