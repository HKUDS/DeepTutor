import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import RoutingNotice from "@/components/chat/home/RoutingNotice";
import {
  parseCapabilityRoute,
  shouldShowRoutingNotice,
} from "@/features/chat/routing/capability-route";

initI18n("en");

describe("routing notice visibility", () => {
  it("shows only for an executed Auto switch", () => {
    expect(
      shouldShowRoutingNotice({
        auto_routed: true,
        outcome: "route",
        capability: "deep_question",
        reason: "The user explicitly asked to generate a quiz question set.",
      }),
    ).toBe(true);
  });

  it("hides when Auto did not switch the turn", () => {
    expect(
      shouldShowRoutingNotice({
        auto_routed: false,
        outcome: "abstain",
        capability: "chat",
      }),
    ).toBe(false);
  });

  it("hides while a confirmation is parked", () => {
    expect(
      shouldShowRoutingNotice({
        auto_routed: false,
        outcome: "confirm",
        capability: "chat",
      }),
    ).toBe(false);
  });

  it("reads capabilityRoute rather than the executed capability alone", () => {
    expect(
      parseCapabilityRoute({
        auto_routed: true,
        outcome: "route",
        capability: "visualize",
        reason: "The user explicitly asked to draw a diagram.",
      }),
    ).toEqual({
      auto_routed: true,
      outcome: "route",
      capability: "visualize",
      reason: "The user explicitly asked to draw a diagram.",
    });
    expect(parseCapabilityRoute({ capability: "deep_question" })).toBeNull();
  });

  it("renders a compact single-row notice with tooltip note, reason, and Chat-only action", () => {
    const onReturnToChatOnly = vi.fn();
    render(
      <RoutingNotice
        route={{
          auto_routed: true,
          outcome: "route",
          capability: "deep_solve",
          reason: "The user explicitly asked for a complete step-by-step solution.",
        }}
        onReturnToChatOnly={onReturnToChatOnly}
      />,
    );
    const bar = screen.getByRole("status");
    expect(bar.className).toContain("min-h-[28px]");
    expect(bar).toHaveAttribute(
      "title",
      "This turn switched to Deep Solve. The conversation default is unchanged. The user explicitly asked for a complete step-by-step solution.",
    );
    expect(screen.getByText("Auto → Deep Solve")).toBeVisible();
    expect(
      screen.getByText(
        "The user explicitly asked for a complete step-by-step solution.",
      ),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Return to Chat-only" }),
    ).toBeVisible();
  });
});
