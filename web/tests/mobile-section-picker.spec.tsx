import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FileText, Settings } from "lucide-react";
import { MobileSectionPicker } from "@/shared/ui/MobileSectionPicker";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_match, name: string) => String(values?.[name] ?? "")),
  }),
}));

const options = [
  { key: "files" as const, label: "Files", Icon: FileText },
  { key: "settings" as const, label: "Settings", Icon: Settings },
];

describe("MobileSectionPicker", () => {
  it("opens the bottom sheet, selects a section and closes with Escape", () => {
    const onChange = vi.fn();
    render(<MobileSectionPicker options={options} value="files" onChange={onChange} />);

    const trigger = screen.getByRole("button", { name: /Section.*Files/ });
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("2 sections")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /Files/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    fireEvent.click(within(dialog).getByRole("button", { name: /Settings/ }));
    expect(onChange).toHaveBeenCalledWith("settings");
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Section.*Files/ }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

it("closes the bottom sheet when the viewport reaches the desktop breakpoint", () => {
  let desktop = false;
  const listeners = new Set<() => void>();
  const original = window.matchMedia;
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn((query: string) => ({
      get matches() {
        return desktop;
      },
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: (_type: string, listener: () => void) => {
        listeners.add(listener);
      },
      removeEventListener: (_type: string, listener: () => void) => {
        listeners.delete(listener);
      },
      dispatchEvent: vi.fn(() => false),
    })),
  });
  try {
    render(<MobileSectionPicker options={options} value="files" onChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Section.*Files/ }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(document.body.style.overflow).toBe("hidden");

    desktop = true;
    act(() => {
      for (const listener of listeners) listener();
    });

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.style.overflow).toBe("");
    expect(listeners.size).toBe(0);
  } finally {
    Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: original });
  }
});
