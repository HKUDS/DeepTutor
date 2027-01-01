import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import ModelSelector, {
  flyoutViewportLeft,
  menuVerticalFit,
  menuViewportOffset,
} from "@/components/chat/home/ModelSelector";
import type { LLMOption } from "@/lib/llm-options";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const option: LLMOption = {
  profile_id: "p-oa",
  profile_name: "OpenAI",
  model_id: "m-oa",
  model_name: "gemini-2.5-flash",
  model: "gemini-2.5-flash",
  provider: "openai",
  provider_label: "OpenAI",
  is_active_default: true,
};

function renderSelector() {
  render(
    <ModelSelector
      options={[option]}
      activeDefault={{ profile_id: "p-oa", model_id: "m-oa" }}
      value={{ profile_id: "p-oa", model_id: "m-oa" }}
      loading={false}
      error={false}
      onChange={() => {}}
    />,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

it("keeps a right-aligned menu inside the viewport", () => {
  // 360px phone, trigger right edge at 96px: a 280px panel right-aligned to
  // the trigger would start at -184px and clip every row label.
  expect(menuViewportOffset(96, 360)).toBe(192);
  expect(menuViewportOffset(280, 360)).toBe(8);
  // Wide screens keep the natural right alignment.
  expect(menuViewportOffset(1000, 1024)).toBe(0);
  // Even a viewport narrower than the panel gets symmetric margins.
  expect(menuViewportOffset(150, 300)).toBeGreaterThan(0);
});

it("never makes the menu taller than the visible part of the page", () => {
  const page = { top: 54, bottom: 900 };
  expect(menuVerticalFit({ top: 600, bottom: 632 }, page, "top")).toEqual({ side: "top", maxHeight: 280 });
  // The header cuts the page at 54px: only 232px are left above the trigger.
  expect(menuVerticalFit({ top: 300, bottom: 332 }, page, "top")).toEqual({ side: "top", maxHeight: 232 });
  // Too cramped above, so it opens below.
  expect(menuVerticalFit({ top: 120, bottom: 152 }, page, "top")).toEqual({ side: "bottom", maxHeight: 280 });
});

it("keeps the reasoning flyout inside the viewport when neither side fits", () => {
  // Reviewer's 430px case: the shifted menu spans 8..288. The right side would
  // end at 490px and the left side would start at -194px, so it stacks over
  // the menu instead of becoming unreachable.
  expect(flyoutViewportLeft(8, 288, 430, 196)).toBe(226);
  expect(flyoutViewportLeft(8, 288, 430, 176)).toBe(246);
  // Wide screens keep the flyout on the right.
  expect(flyoutViewportLeft(700, 980, 1440, 196)).toBe(986);
  // Near the right edge it still has room to flip left.
  expect(flyoutViewportLeft(1100, 1380, 1440, 196)).toBe(898);
});

it("shifts the open menu back on screen and follows a resize", () => {
  const viewport = vi.spyOn(window, "innerWidth", "get").mockReturnValue(360);
  const rect = vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockReturnValue({
      x: 16,
      y: 0,
      left: 16,
      right: 96,
      top: 0,
      bottom: 32,
      width: 80,
      height: 32,
      toJSON: () => ({}),
    } as DOMRect);

  renderSelector();
  fireEvent.click(screen.getByRole("button", { name: "Select model" }));

  const menu = screen.getByTestId("model-selector-menu");
  expect(menu.style.transform).toBe("translateX(192px)");

  // A desktop viewport puts the trigger far enough right that the natural
  // right alignment fits, so the shift goes away.
  viewport.mockReturnValue(1024);
  rect.mockReturnValue({
    x: 920,
    y: 0,
    left: 920,
    right: 1000,
    top: 0,
    bottom: 32,
    width: 80,
    height: 32,
    toJSON: () => ({}),
  } as DOMRect);
  fireEvent(window, new Event("resize"));
  expect(menu.style.transform).toBe("");
});

it("renders the reasoning flyout at the clamped viewport position", () => {
  const levelsOption: LLMOption = {
    ...option,
    supported_reasoning_efforts: ["low", "medium", "high"],
  };
  const viewport = vi.spyOn(window, "innerWidth", "get").mockReturnValue(430);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      const rect = (
        left: number,
        right: number,
        top: number,
        bottom: number,
      ) =>
        ({
          x: left,
          y: top,
          left,
          right,
          top,
          bottom,
          width: right - left,
          height: bottom - top,
          toJSON: () => ({}),
        }) as DOMRect;
      if (this.dataset.testid === "model-selector-menu") {
        return rect(8, 288, 500, 700);
      }
      if (this.getAttribute("aria-label")?.includes(" | ")) {
        return rect(8, 288, 600, 630);
      }
      return rect(100, 180, 700, 732);
    },
  );

  render(
    <ModelSelector
      options={[levelsOption]}
      activeDefault={{ profile_id: "p-oa", model_id: "m-oa" }}
      value={{ profile_id: "p-oa", model_id: "m-oa" }}
      loading={false}
      error={false}
      onChange={() => {}}
      onSelectReasoning={() => {}}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Select model" }));

  const menu = screen.getByTestId("model-selector-menu");
  expect(menu.style.transform).toBe("translateX(108px)");

  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "gemini-2.5-flash | OpenAI" }),
  );
  const flyout = screen.getByRole("region", { name: "Reasoning effort" });
  // 430px viewport, menu 8..288: the 196px flyout clamps to 226..422, i.e.
  // 218px from the menu's left edge.
  expect((flyout as HTMLElement).style.left).toBe("218px");

  // Shrinking with the flyout open must not keep the old geometry: the
  // flyout closes on resize and reopens with the 320px clamp.
  viewport.mockReturnValue(320);
  fireEvent(window, new Event("resize"));
  expect(
    screen.queryByRole("region", { name: "Reasoning effort" }),
  ).toBeNull();

  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "gemini-2.5-flash | OpenAI" }),
  );
  const reopened = screen.getByRole("region", { name: "Reasoning effort" });
  expect((reopened as HTMLElement).style.left).toBe("108px");
});
