import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import WhisperPage from "@/app/(shell)/(workspace)/whisper/page";

const { catalog, send } = vi.hoisted(() => ({
  catalog: vi.fn<() => null | ((name: string) => boolean)>(),
  send: vi.fn(),
}));

vi.mock("@/features/capabilities/useCapabilityCatalog", () => ({
  useCapabilityFilter: catalog,
}));
vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    send = send;
    connect() {}
    disconnect() {}
  },
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it.each([true, false])("keeps a pending room from submitting before availability resolves to %s", (available) => {
  catalog.mockReturnValue(null);
  const view = render(<WhisperPage />);
  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: "My draft" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  expect(input).toHaveValue("My draft");
  expect(send).not.toHaveBeenCalled();

  catalog.mockReturnValue((name) => available && name === "whisper_visitor");
  view.rerender(<WhisperPage />);
  if (available) {
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith(expect.objectContaining({
      type: "start_turn", capability: "whisper_visitor", content: "My draft",
    }));
  } else {
    expect(screen.getByText("Whisper is not installed on this server")).toBeVisible();
    expect(send).not.toHaveBeenCalled();
  }
});
