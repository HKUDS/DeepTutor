import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import ResearchConfirmCard, {
  readResearchConfirmation,
} from "@/components/chat/home/ResearchConfirmCard";
import { ChatMessageList } from "@/features/chat/messages";
import { pendingAskUserKeyInMessages } from "@/lib/ask-user-state";
import type { ParallelTaskOverview } from "@/lib/session-api";

initI18n("en");

describe("research confirmation card", () => {
  it("reads the parked waiting_input payload", () => {
    expect(
      readResearchConfirmation([
        {
          type: "wait_for_input",
          metadata: {
            research_confirmation: {
              turn_id: "turn-1",
              status: "waiting_input",
              choices: ["background", "foreground", "chat"],
            },
          },
        },
      ]),
    ).toEqual({
      turn_id: "turn-1",
      status: "waiting_input",
      choices: ["background", "foreground", "chat"],
    });
  });

  it("shows three choices and does not start research by itself", () => {
    const onChoose = vi.fn();
    render(
      <ResearchConfirmCard
        confirmation={{
          turn_id: "turn-1",
          status: "waiting_input",
          choices: ["background", "foreground", "chat"],
        }}
        onChoose={onChoose}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Run in this conversation" }));
    expect(onChoose).toHaveBeenCalledWith("foreground");
    expect(
      screen.getByRole("button", { name: "Run in background (recommended)" }),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Stay in Chat" })).toBeVisible();
    expect(screen.getByText("Waiting for confirmation")).toBeVisible();
    expect(screen.getByText("This confirmation stays after refresh")).toBeVisible();
  });

  it("disables background launch and explains the 3-task limit", () => {
    const onChoose = vi.fn();
    render(
      <ResearchConfirmCard
        confirmation={{
          turn_id: "turn-1",
          status: "waiting_input",
          choices: ["background", "foreground", "chat"],
        }}
        backgroundDisabled
        backgroundLimit={3}
        onChoose={onChoose}
      />,
    );
    const background = screen.getByRole("button", {
      name: "Run in background (recommended)",
    });
    expect(background).toBeDisabled();
    expect(background).toHaveAccessibleDescription(
      "Background task limit reached (3/3)",
    );
    expect(
      screen.getByText("Background task limit reached (3/3)", {
        selector: "span:not(.sr-only)",
      }),
    ).toBeVisible();
    fireEvent.click(background);
    expect(onChoose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stay in Chat" }));
    expect(onChoose).toHaveBeenCalledWith("chat");
  });

  it("disables the parked transcript background choice when the parent is at the cap", async () => {
    const overview: ParallelTaskOverview = {
      parent_session_id: "parent-1",
      active_count: 3,
      limit: 3,
      tasks: [],
    };
    render(
      <ChatMessageList
        messages={[
          {
            id: 1,
            role: "assistant",
            content: "",
            parentMessageId: null,
            events: [
              {
                type: "wait_for_input",
                source: "capability_routing",
                stage: "responding",
                content: "",
                session_id: "parent-1",
                turn_id: "turn-1",
                seq: 1,
                timestamp: 0,
                metadata: {
                  research_confirmation: {
                    turn_id: "turn-1",
                    status: "waiting_input",
                    choices: ["background", "foreground", "chat"],
                  },
                },
              },
            ],
          },
        ]}
        isStreaming
        backgroundOverview={overview}
        onCopyAssistantMessage={async () => undefined}
        onRegenerateMessage={() => undefined}
        onSubmitUserReply={() => true}
      />,
    );
    expect(
      await screen.findByRole("button", { name: "Run in background (recommended)" }),
    ).toBeDisabled();
    expect(
      screen.getByText("Background task limit reached (3/3)", {
        selector: "span:not(.sr-only)",
      }),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Run in this conversation" }),
    ).toBeEnabled();
  });

  it("renders dynamic mode labels for non-research confirm-gated capabilities", () => {
    render(
      <ResearchConfirmCard
        confirmation={{
          turn_id: "turn-2",
          status: "waiting_input",
          choices: ["background", "foreground", "chat"],
          capability: "video_lesson",
        }}
        onChoose={() => undefined}
      />,
    );
    expect(
      screen.getByRole("group", { name: "Video Lesson needs confirmation" }),
    ).toBeVisible();
    expect(screen.getByText("Video Lesson has not started")).toBeVisible();
    expect(
      screen.getByText(
        "Choose whether to run it in the background, in this conversation, or stay in Chat.",
      ),
    ).toBeVisible();
  });

  it("renders only foreground and chat choices for non-background modes", () => {
    expect(
      readResearchConfirmation([
        {
          type: "wait_for_input",
          metadata: {
            research_confirmation: {
              turn_id: "turn-3",
              status: "waiting_input",
              choices: ["foreground", "chat"],
              capability: "deep_solve",
            },
          },
        },
      ]),
    ).toEqual({
      turn_id: "turn-3",
      status: "waiting_input",
      choices: ["foreground", "chat"],
      capability: "deep_solve",
    });

    render(
      <ResearchConfirmCard
        confirmation={{
          turn_id: "turn-3",
          status: "waiting_input",
          choices: ["foreground", "chat"],
          capability: "deep_solve",
        }}
        onChoose={() => undefined}
      />,
    );
    expect(
      screen.queryByRole("button", { name: "Run in background (recommended)" }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Run in this conversation" }),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Stay in Chat" })).toBeVisible();
    expect(
      screen.getByText(
        "Choose whether to run it in this conversation or stay in Chat.",
      ),
    ).toBeVisible();
  });

  it("includes research_confirmation in pendingAskUserKeyInMessages fingerprints", () => {
    const k1 = pendingAskUserKeyInMessages(
      [
        {
          events: [
            {
              type: "wait_for_input",
              source: "capability_routing",
              stage: "responding",
              content: "",
              session_id: "s1",
              turn_id: "turn-a",
              seq: 1,
              timestamp: 0,
              metadata: {
                research_confirmation: {
                  turn_id: "turn-a",
                  status: "waiting_input",
                  choices: ["background", "foreground", "chat"],
                },
              },
            },
          ],
        },
      ],
      "turn-a",
    );
    const k2 = pendingAskUserKeyInMessages(
      [
        {
          events: [
            {
              type: "wait_for_input",
              source: "capability_routing",
              stage: "responding",
              content: "",
              session_id: "s1",
              turn_id: "turn-b",
              seq: 1,
              timestamp: 0,
              metadata: {
                research_confirmation: {
                  turn_id: "turn-b",
                  status: "waiting_input",
                  choices: ["background", "foreground", "chat"],
                },
              },
            },
          ],
        },
      ],
      "turn-b",
    );
    expect(k1).toContain("confirm:turn-a");
    expect(k2).toContain("confirm:turn-b");
    expect(k1).not.toBe(k2);
  });
});
