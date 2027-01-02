import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import KnowledgeHome from "@/components/knowledge/KnowledgeHome";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it("moves focus and selection with the arrow, Home and End keys", () => {
  const onSectionChange = vi.fn();
  render(
    <KnowledgeHome
      kbs={[]}
      providers={[]}
      onOpenKb={vi.fn()}
      onOpenEngine={vi.fn()}
      onOpenSource={vi.fn()}
      onCreate={vi.fn()}
      activeSection="knowledge-bases"
      onSectionChange={onSectionChange}
    />,
  );

  const bases = screen.getByRole("tab", { name: /Knowledge bases/ });
  const engines = screen.getByRole("tab", { name: /Knowledge engines/ });

  expect(bases).toHaveAttribute("tabindex", "0");
  expect(engines).toHaveAttribute("tabindex", "-1");
  expect(bases).toHaveAttribute("aria-controls", "knowledge-bases-panel");
  expect(engines).not.toHaveAttribute("aria-controls");

  fireEvent.keyDown(bases, { key: "ArrowRight" });
  expect(onSectionChange).toHaveBeenLastCalledWith("knowledge-engines");
  expect(engines).toHaveFocus();

  fireEvent.keyDown(engines, { key: "Home" });
  expect(onSectionChange).toHaveBeenLastCalledWith("knowledge-bases");
  expect(bases).toHaveFocus();

  fireEvent.keyDown(bases, { key: "End" });
  expect(onSectionChange).toHaveBeenLastCalledWith("knowledge-engines");
  expect(engines).toHaveFocus();
});
