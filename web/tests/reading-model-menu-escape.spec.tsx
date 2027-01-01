import { fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import ModelSelector from "@/components/chat/home/ModelSelector";
import { useModelMenuEscape } from "@/components/reading/workspace/useModelMenuEscape";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const onChange = vi.fn();
/** Stands in for learning mode, which also leaves on a document-level Escape. */
const workspaceEscape = vi.fn();

function Companion() {
  const ref = useRef<HTMLDivElement>(null);
  useModelMenuEscape(ref);
  return (
    <div ref={ref}>
      <textarea aria-label="message" />
      <ModelSelector
        options={[
          {
            profile_id: "p",
            profile_name: "Cloud",
            model_id: "m",
            model_name: "deepseek",
            model: "deepseek",
            provider: "deepseek",
            provider_label: "DeepSeek",
            is_active_default: true,
          },
        ]}
        activeDefault={{ profile_id: "p", model_id: "m" }}
        value={null}
        loading={false}
        error={false}
        onChange={onChange}
      />
    </div>
  );
}

const trigger = () => screen.getByRole("button", { name: "Select model" });
const menu = () => screen.queryByTestId("model-selector-menu");

beforeEach(() => {
  vi.clearAllMocks();
  document.addEventListener("keydown", workspaceEscape);
});
afterEach(() => document.removeEventListener("keydown", workspaceEscape));

it("closes the open menu on one Escape and returns focus to its button", () => {
  render(<Companion />);
  fireEvent.click(trigger());
  const row = screen.getByRole("button", { name: "deepseek | Cloud" });
  row.focus();

  fireEvent.keyDown(row, { key: "Escape" });

  expect(menu()).toBeNull();
  expect(trigger()).toHaveFocus();
  expect(onChange).not.toHaveBeenCalled();
  expect(workspaceEscape).not.toHaveBeenCalled();
});

it("closes the menu when focus never entered it", () => {
  render(<Companion />);
  fireEvent.click(trigger());

  fireEvent.keyDown(document.body, { key: "Escape" });

  expect(menu()).toBeNull();
  expect(trigger()).toHaveFocus();
});

it("leaves Escape alone while the menu is closed or an IME is composing", () => {
  render(<Companion />);
  const message = screen.getByRole("textbox", { name: "message" });
  message.focus();
  fireEvent.keyDown(message, { key: "Escape" });
  expect(workspaceEscape).toHaveBeenCalledTimes(1);
  expect(message).toHaveFocus();

  fireEvent.click(trigger());
  fireEvent.keyDown(message, { key: "Escape", isComposing: true });
  expect(menu()).not.toBeNull();
});
