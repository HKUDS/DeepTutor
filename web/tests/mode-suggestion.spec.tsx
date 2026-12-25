import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import ModeSuggestionBar from "@/components/chat/home/ModeSuggestionBar";
import { shouldShowModeSuggestion } from "@/features/chat/routing/capability-route";

initI18n("en");

describe("mode suggestion bar", () => {
  it("shows only for a suggest outcome", () => {
    expect(
      shouldShowModeSuggestion({
        auto_routed: false,
        outcome: "suggest",
        capability: "mastery_path",
        suggested_capability: "deep_question",
      }),
    ).toBe(true);
    expect(
      shouldShowModeSuggestion({
        auto_routed: true,
        outcome: "route",
        capability: "deep_question",
      }),
    ).toBe(false);
  });

  it("renders a compact dashed single-row suggestion bar and accepts once", () => {
    const onAccept = vi.fn();
    render(
      <ModeSuggestionBar
        route={{
          auto_routed: false,
          outcome: "suggest",
          capability: "mastery_path",
          suggested_capability: "deep_question",
          reason: "The user explicitly asked to generate a quiz question set.",
        }}
        onAccept={onAccept}
      />,
    );
    const bar = screen.getByRole("status");
    expect(bar.className).toContain("min-h-[28px]");
    expect(bar.className).toContain("border-dashed");
    fireEvent.click(screen.getByRole("button", { name: "Use Quiz Generation once" }));
    expect(onAccept).toHaveBeenCalledTimes(1);
  });

  it("lets the learner dismiss the suggestion", () => {
    const onDismiss = vi.fn();
    render(
      <ModeSuggestionBar
        route={{
          auto_routed: false,
          outcome: "suggest",
          capability: "mastery_path",
          suggested_capability: "deep_question",
        }}
        onAccept={vi.fn()}
        onDismiss={onDismiss}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
