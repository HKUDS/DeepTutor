import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import CapabilityConfigCard from "@/components/chat/home/CapabilityConfigCard";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => (key === "Choose a mode." ? "请选择模式。" : key),
  }),
}));

it("translates error keys and leaves translated text alone", () => {
  render(
    <CapabilityConfigCard
      capability="deep_research"
      confirmed={false}
      canConfirm={false}
      validationErrors={["Choose a mode.", "请提供主题，例如: 极限"]}
      onConfirm={vi.fn()}
    >
      <div />
    </CapabilityConfigCard>,
  );
  const items = screen.getAllByRole("listitem").map((item) => item.textContent);
  expect(items).toEqual(["• 请选择模式。", "• 请提供主题，例如: 极限"]);
});
