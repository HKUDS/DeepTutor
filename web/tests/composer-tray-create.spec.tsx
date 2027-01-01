import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ComposerTray } from "@/components/chat/home/ComposerTray";
import { CHAT_CAPABILITIES } from "@/features/capabilities/presentation";
import { UI_LAYOUTS, writeStoredUiLayout } from "@/lib/ui-layout";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

beforeEach(() => localStorage.clear());

it.each(UI_LAYOUTS)("keeps only the mode and preferences in the %s layout", (layout) => {
  writeStoredUiLayout(layout);
  render(
    <ComposerTray
      placement="down"
      mode={{ capabilities: CHAT_CAPABILITIES, value: "", onChange: vi.fn() }}
      answer={{ persona: { value: "", onChange: vi.fn() } }}
    />,
  );
  for (const name of [/^Mode/, /^Preferences/]) {
    expect(screen.getByRole("button", { name })).toBeInTheDocument();
  }
  expect(screen.getAllByRole("button")).toHaveLength(2);
});

it("offers skills and HTML next to the mode", () => {
  const onChange = vi.fn();
  const { rerender } = render(<ComposerTray placement="down" create={{ value: null, onChange }} />);
  fireEvent.click(screen.getByRole("button", { name: "Create" }));
  expect(screen.getAllByRole("option")).toHaveLength(2);
  fireEvent.click(screen.getByRole("option", { name: /HTML/ }));
  expect(onChange).toHaveBeenLastCalledWith("html");

  rerender(<ComposerTray placement="down" create={{ value: "html", onChange }} />);
  fireEvent.click(screen.getByRole("button", { name: /Create/ }));
  fireEvent.click(screen.getByRole("option", { name: /HTML/ }));
  expect(onChange).toHaveBeenLastCalledWith(null);
});
