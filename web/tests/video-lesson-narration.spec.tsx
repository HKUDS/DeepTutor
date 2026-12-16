import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import VideoLessonViewer from "@/components/video-lesson/VideoLessonViewer";
import { AssistantMessage } from "@/features/chat/messages/ChatMessageList";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { compactTracePreview } from "@/features/chat/trace/memory";
import { initI18n } from "@/i18n/init";
import { ApiError } from "@/shared/api/errors";
import {
  fetchVideoLessonNarration,
  recordVideoLessonNarration,
  type VideoLessonNarration,
} from "@/lib/video-lesson-api";
import { extractVideoLessonResult, type VideoLessonResult } from "@/lib/video-lesson-types";

vi.mock("@/lib/video-lesson-api", () => ({
  fetchVideoLessonNarration: vi.fn(),
  recordVideoLessonNarration: vi.fn(),
}));

initI18n("en");

const url = "/files/outputs/workspace/chat/video_lesson/turn-1/artifacts/lesson.html";
const openai = { provider: "openai", label: "OpenAI", model: "gpt-4o-mini-tts", voice: "alloy", billed: true };

function narration(overrides: Partial<VideoLessonNarration> = {}): VideoLessonNarration {
  return { available: true, recording: false, scenes: 3, missing: [], voice: openai, ...overrides };
}

function lesson(render: Record<string, unknown>): VideoLessonResult {
  const result = extractVideoLessonResult({
    title: "Calculus",
    artifacts: [{ type: "html", url, filename: "lesson.html" }],
    render: { duration_seconds: 90, attempts: [], ...render },
  });
  if (!result) throw new Error("fixture is not a video lesson");
  return result;
}

const frame = () => screen.getByTitle("Calculus");

afterEach(() => {
  vi.useRealTimers();
  vi.mocked(fetchVideoLessonNarration).mockReset();
  vi.mocked(recordVideoLessonNarration).mockReset();
});

describe("saved video lesson narration", () => {
  it("retries only the silent scenes after a confirmation, then reloads the lesson", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue(narration({ missing: ["s2"] }));
    vi.mocked(recordVideoLessonNarration).mockResolvedValue(narration({ duration_seconds: 75 }));
    render(<VideoLessonViewer result={lesson({ narration: { scenes: 3, voiced: 2 } })} />);

    expect(await screen.findByText("Some scenes have no narration (1 of 3).")).toBeInTheDocument();
    expect(vi.mocked(fetchVideoLessonNarration).mock.calls[0][0]).toBe("turn-1");
    fireEvent.click(await screen.findByRole("button", { name: "Retry missing narration" }));

    const dialog = screen.getByRole("alertdialog", { name: "Retry missing narration" });
    expect(dialog).toHaveTextContent("1 scenes will be recorded with OpenAI · gpt-4o-mini-tts · alloy.");
    expect(dialog).toHaveTextContent("Your speech provider may charge for every scene recorded.");
    expect(dialog).toHaveTextContent("Scenes that already have narration keep their audio.");
    expect(recordVideoLessonNarration).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(within(dialog).getByRole("button", { name: "Record" })));

    expect(recordVideoLessonNarration).toHaveBeenCalledWith("turn-1", "missing");
    expect(screen.queryByText("Some scenes have no narration (1 of 3).")).toBeNull();
    expect(frame().getAttribute("src")).toContain("v=1");
    expect(screen.getByText("75 s")).toBeInTheDocument();
  });

  it("offers a single generate action on a lesson that was saved silent", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue(
      narration({ scenes: 2, missing: ["s1", "s2"], voice: { ...openai, provider: "edge", label: "Microsoft Edge (free)", billed: false } }),
    );
    render(<VideoLessonViewer result={lesson({ narrated: false, narration: { scenes: 2, voiced: 0 } })} />);

    expect(screen.getByText("This lesson has no narration.")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Generate narration" }));
    expect(screen.queryByRole("button", { name: "Re-record narration" })).toBeNull();
    const dialog = screen.getByRole("alertdialog", { name: "Generate narration" });
    expect(dialog).toHaveTextContent("2 scenes will be recorded");
    expect(dialog).not.toHaveTextContent("may charge");
  });

  it("warns about the generation-time failure but shows no actions for a lesson without saved narration", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue({ available: false, recording: false, scenes: 0, missing: [] });
    render(<VideoLessonViewer result={lesson({ narrated: false })} />);

    expect(screen.getByText("This lesson has no narration.")).toBeInTheDocument();
    await act(async () => {});
    expect(fetchVideoLessonNarration).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /narration/ })).toBeNull();
  });

  it("re-records every scene, keeps the lesson and reports the failure when a scene fails", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue(narration());
    vi.mocked(recordVideoLessonNarration).mockRejectedValue(
      new ApiError({
        code: "http_502",
        message: "1 of 3 scenes could not be recorded. The lesson is unchanged.",
        retryable: true,
        scope: "network",
        status: 502,
      }),
    );
    render(<VideoLessonViewer result={lesson({ narration: { scenes: 3, voiced: 3 } })} />);

    expect(screen.queryByText(/no narration/)).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Re-record narration" }));
    const dialog = screen.getByRole("alertdialog", { name: "Re-record narration" });
    expect(dialog).toHaveTextContent("3 scenes will be recorded");
    expect(dialog).toHaveTextContent("The current narration is replaced only if every scene records successfully.");
    await act(async () => fireEvent.click(within(dialog).getByRole("button", { name: "Record" })));

    expect(recordVideoLessonNarration).toHaveBeenCalledWith("turn-1", "all");
    expect(screen.getByRole("alert")).toHaveTextContent("1 of 3 scenes could not be recorded. The lesson is unchanged.");
    expect(frame().getAttribute("src")).not.toContain("v=");
    expect(screen.getByRole("button", { name: "Re-record narration" })).toBeEnabled();
  });

  it("disables the actions while a recording runs so a second click cannot start another", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue(narration({ missing: ["s3"] }));
    const pending = Promise.withResolvers<VideoLessonNarration>();
    vi.mocked(recordVideoLessonNarration).mockReturnValue(pending.promise);
    render(<VideoLessonViewer result={lesson({ narration: { scenes: 3, voiced: 2 } })} />);

    fireEvent.click(await screen.findByRole("button", { name: "Re-record narration" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Record" })));

    expect(screen.getByRole("status")).toHaveTextContent("Recording narration…");
    const rerecord = screen.getByRole("button", { name: "Re-record narration" });
    const retry = screen.getByRole("button", { name: "Retry missing narration" });
    expect(rerecord).toBeDisabled();
    expect(retry).toBeDisabled();
    fireEvent.click(rerecord);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(recordVideoLessonNarration).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve(narration()));
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("button", { name: "Re-record narration" })).toBeEnabled();
  });

  it("shows a recording started elsewhere and reloads the lesson once it finishes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(fetchVideoLessonNarration)
      .mockResolvedValueOnce(narration({ recording: true, missing: ["s1"] }))
      .mockResolvedValue(narration());
    render(<VideoLessonViewer result={lesson({ narration: { scenes: 3, voiced: 2 } })} />);

    expect(await screen.findByRole("status")).toHaveTextContent("Recording narration…");
    expect(screen.getByRole("button", { name: "Retry missing narration" })).toBeDisabled();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });

    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText(/no narration/)).toBeNull();
    expect(frame().getAttribute("src")).toContain("v=1");
  });

  it("restores the narration status and actions when a saved conversation is reopened", async () => {
    vi.mocked(fetchVideoLessonNarration).mockResolvedValue(narration({ missing: ["s2"] }));
    const event = (type: StreamEvent["type"], seq: number, metadata = {}, content = ""): StreamEvent => ({
      type, seq, metadata, content, source: "video_lesson", stage: "render_output",
      timestamp: Date.now() / 1000, session_id: "session-1", turn_id: "turn-1",
    });
    const result = event("result", 2, {
      title: "Calculus",
      artifacts: [{ type: "html", url, filename: "lesson.html" }],
      render: { duration_seconds: 90, attempts: [], narrated: true, narration: { scenes: 3, voiced: 2 } },
    });
    const done = event("done", 3, { status: "completed" });
    const { events } = compactTracePreview([event("content", 1, {}, "Summary"), result, done]);
    render(<AssistantMessage msg={{ capability: "video_lesson", content: "Summary", events }} isStreaming={false} />);

    expect(await screen.findByText("Some scenes have no narration (1 of 3).")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Retry missing narration" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Re-record narration" })).toBeEnabled();
  });
});
