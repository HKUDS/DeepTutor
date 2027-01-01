import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import KnowledgeSelector from "@/components/chat/home/KnowledgeSelector";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

afterEach(cleanup);

it("marks a base selected even when the saved ref uses another spelling", () => {
  render(
    <KnowledgeSelector
      embedded
      knowledgeBases={[
        { id: "user:kb:Loss Models", name: "Loss Models" },
        { id: "user:kb:精算模型与数据分析", name: "精算模型与数据分析" },
        { id: "user:kb:概率论", name: "概率论" },
      ]}
      selected={["account:kb:Loss Models", "account:kb:精算模型与数据分析"]}
      onToggle={() => {}}
    />,
  );

  for (const name of ["Loss Models", "精算模型与数据分析"]) {
    expect(screen.getByText(name).closest("button")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  }
  expect(screen.getByText("概率论").closest("button")).toHaveAttribute(
    "aria-pressed",
    "false",
  );
});

it("toggles with the library ref, not the saved spelling", () => {
  const onToggle = vi.fn();
  render(
    <KnowledgeSelector
      embedded
      knowledgeBases={[{ id: "user:kb:Loss Models", name: "Loss Models" }]}
      selected={["account:kb:Loss Models"]}
      onToggle={onToggle}
    />,
  );

  screen.getByText("Loss Models").closest("button")!.click();
  expect(onToggle).toHaveBeenCalledWith("Loss Models");
});
