import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import ModelSelector from "@/components/chat/home/ModelSelector";
import type { LLMOption } from "@/lib/llm-options";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const hy4flash: LLMOption = {
  profile_id: "p-oa",
  profile_name: "OpenAI",
  model_id: "m-hy",
  model_name: "hy4flash",
  model: "hy4flash",
  provider: "openai",
  provider_label: "OpenAI",
  is_active_default: true,
};

const originalInnerWidth = window.innerWidth;

function setInnerWidth(width: number) {
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: width,
  });
}

function stubAnchor(rect: DOMRect) {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      if (
        this.matches("div.relative") &&
        this.querySelector('button[aria-label="Select model"]')
      ) {
        return rect;
      }
      return new DOMRect();
    },
  );
}

function renderSelector() {
  render(
    <ModelSelector
      options={[hy4flash]}
      activeDefault={{ profile_id: "p-oa", model_id: "m-hy" }}
      value={{ profile_id: "p-oa", model_id: "m-hy" }}
      loading={false}
      error={false}
      onChange={vi.fn()}
    />,
  );
}

function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "Select model" }));
  const row = screen.getByRole("button", { name: "hy4flash | OpenAI" });
  const menu = row.closest("div.absolute");
  if (!(menu instanceof HTMLElement)) {
    throw new Error("model menu missing");
  }
  return menu;
}

afterEach(() => {
  setInnerWidth(originalInnerWidth);
});

it("clamps the open menu to the trigger so a narrow screen does not crop names on the left", () => {
  setInnerWidth(360);
  stubAnchor(new DOMRect(194, 400, 36, 32));
  renderSelector();

  const menu = openMenu();

  // Trigger right edge is 230. min(280, 360-32, 230-16) = 214, so the left
  // edge stays at 16 instead of 230-280 = -50.
  expect(menu).toHaveStyle({ width: "214px" });
  expect(menu.className).toContain("right-0");
  expect(menu.className).not.toContain("left-0");
  expect(menu.className).toContain("w-[min(280px,calc(100vw-32px))]");
});

it("keeps the 280px cap when the trigger has room inside the viewport", () => {
  setInnerWidth(1280);
  stubAnchor(new DOMRect(860, 400, 40, 32));
  renderSelector();

  const menu = openMenu();

  expect(menu).toHaveStyle({ width: "280px" });
  expect(menu.className).toContain("right-0");
  expect(menu.className).not.toContain("left-0");
});
