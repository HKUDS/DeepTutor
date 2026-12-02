import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ComposerKnowledgeChip from "@/components/chat/home/ComposerKnowledgeChip";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it("exposes the removal action when a keyboard user focuses the knowledge chip", () => {
  const remove = vi.fn();
  render(<ComposerKnowledgeChip names={["Chemistry"]} onOpen={() => {}} onRemove={remove} />);
  const chip = screen.getByRole("button", { name: "Chemistry" });
  act(() => chip.focus());
  const button = screen.getByRole("button", { name: "Remove Chemistry" });
  act(() => button.focus());
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(remove).toHaveBeenCalledOnce();
});
