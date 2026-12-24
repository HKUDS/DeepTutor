import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import ResearchConfirmCard, {
  readResearchConfirmation,
} from "@/components/chat/home/ResearchConfirmCard";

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
});
