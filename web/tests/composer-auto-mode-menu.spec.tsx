import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ComposerTray } from "@/components/chat/home/ComposerTray";
import { CHAT_CAPABILITIES } from "@/features/capabilities/presentation";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("merged Auto and mode selector", () => {
  it("keeps the selector in the tray and shows Auto when conversation Auto is on", () => {
    render(
      <ComposerTray
        placement="down"
        mode={{
          capabilities: CHAT_CAPABILITIES,
          value: "",
          onChange: vi.fn(),
          autoRouteEnabled: true,
          onAutoRouteChange: vi.fn(),
        }}
      />,
    );
    expect(screen.getByRole("button", { name: /Mode/ })).toHaveTextContent("Auto");
  });

  it("persists Auto or Chat-only only from an explicit menu choice", () => {
    const onAutoRouteChange = vi.fn();
    const onChange = vi.fn();
    render(
      <ComposerTray
        placement="down"
        mode={{
          capabilities: CHAT_CAPABILITIES,
          value: "",
          onChange,
          autoRouteEnabled: false,
          onAutoRouteChange,
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Mode/ }));
    fireEvent.click(screen.getByRole("option", { name: /Auto \(smart routing\)/ }));
    expect(onChange).toHaveBeenCalledWith("");
    expect(onAutoRouteChange).toHaveBeenCalledWith(true);
  });

  it("changes capability for a manual specialized mode without rewriting Auto", () => {
    const onAutoRouteChange = vi.fn();
    const onChange = vi.fn();
    render(
      <ComposerTray
        placement="down"
        mode={{
          capabilities: CHAT_CAPABILITIES,
          value: "",
          onChange,
          autoRouteEnabled: true,
          onAutoRouteChange,
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Mode/ }));
    fireEvent.click(screen.getByRole("option", { name: /Solve/ }));
    expect(onChange).toHaveBeenCalledWith("deep_solve");
    expect(onAutoRouteChange).not.toHaveBeenCalled();
  });
});
