import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import ReasoningEffortSelector from "@/components/chat/home/ReasoningEffortSelector";
import type { LLMOption } from "@/lib/llm-options";
import {
  dropUnvalidatedReasoningEffort,
  effectiveReasoningEffort,
} from "@/lib/reasoning-effort";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const base = {
  profile_name: "Alt",
  model_name: "Alt Model",
  provider: "openai",
  provider_label: "OpenAI",
  is_active_default: false,
} as const;

function option(overrides: Partial<LLMOption>): LLMOption {
  return {
    ...base,
    profile_id: "p-alt",
    model_id: "m-alt",
    model: "gpt-5.2",
    ...overrides,
  } as LLMOption;
}

it("offers only wire-vocabulary levels and reports the choice", () => {
  const onChange = vi.fn();
  render(
    <ReasoningEffortSelector
      option={option({ model: "claude-haiku-5", provider: "anthropic" })}
      value={null}
      onChange={onChange}
    />,
  );
  // The conservative Haiku 5 table offers none/adaptive; adaptive is outside the
  // turn vocabulary, so the menu must not offer it.
  fireEvent.click(screen.getByRole("button", { name: "Reasoning effort" }));
  const items = screen
    .getAllByRole("button")
    .map((button) => button.textContent)
    .filter((text): text is string => Boolean(text));
  expect(items).toContain("Provider default (Auto)");
  expect(items).toContain("None");
  expect(items).not.toContain("Adaptive");
  fireEvent.click(screen.getByRole("button", { name: "None" }));
  expect(onChange).toHaveBeenLastCalledWith("none");
});

it("uses the catalog's supported levels when the model publishes them", () => {
  const onChange = vi.fn();
  render(
    <ReasoningEffortSelector
      option={option({
        supported_reasoning_efforts: ["minimal", "low", "high"],
      })}
      value="low"
      onChange={onChange}
    />,
  );
  // The trigger names the active override (aria-label stays on the control name).
  const trigger = screen.getByRole("button", { name: "Reasoning effort" });
  expect(trigger.textContent).toContain("Low");
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole("button", { name: "High" }));
  expect(onChange).toHaveBeenLastCalledWith("high");
});

it("resets to the provider default with null", () => {
  const onChange = vi.fn();
  render(
    <ReasoningEffortSelector
      option={option({ supported_reasoning_efforts: ["low", "high"] })}
      value="high"
      onChange={onChange}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Reasoning effort" }));
  fireEvent.click(screen.getByRole("button", { name: "Provider default (Auto)" }));
  expect(onChange).toHaveBeenLastCalledWith(null);
});

it("hides when the model exposes no selectable level", () => {
  const { container } = render(
    <ReasoningEffortSelector
      option={option({ model: "gpt-4o", declared_reasoning: false })}
      value={null}
      onChange={vi.fn()}
    />,
  );
  expect(container.firstChild).toBeNull();
});

it("hides while no model option is resolved", () => {
  const { container } = render(
    <ReasoningEffortSelector option={null} value="high" onChange={vi.fn()} />,
  );
  expect(container.firstChild).toBeNull();
});

it("drops a stored value the selected model no longer supports (#641)", () => {
  const onChange = vi.fn();
  render(
    <ReasoningEffortSelector
      option={option({ supported_reasoning_efforts: ["low", "high"] })}
      value="xhigh"
      onChange={onChange}
    />,
  );
  // The stale override is not a selectable level: Auto shows as selected…
  const trigger = screen.getByRole("button", { name: "Reasoning effort" });
  expect(trigger.textContent).toContain("Auto");
  // …and the menu must not re-list it.
  fireEvent.click(trigger);
  const items = screen
    .getAllByRole("button")
    .map((button) => button.textContent)
    .filter((text): text is string => Boolean(text));
  expect(items).not.toContain("Extra high");
  expect(items).toContain("Low");
  expect(items).toContain("High");
  // A real level still reports normally; the composer resets the persisted
  // override through this same onChange path.
  fireEvent.click(screen.getByRole("button", { name: "Low" }));
  expect(onChange).toHaveBeenLastCalledWith("low");
});

it('offers only enabled levels and closes with Escape', () => {
  render(
    <ReasoningEffortSelector
      option={option({ model: 'new-model', enabled_reasoning_efforts: ['low', 'high'] })}
      value="high"
      onChange={vi.fn()}
    />
  )
  const trigger = screen.getByRole('button', { name: 'Reasoning effort' })
  expect(trigger).toHaveTextContent('High')
  fireEvent.click(trigger)
  expect(screen.getByRole('button', { name: 'Low' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Medium' })).toBeNull()
  fireEvent.keyDown(trigger, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(trigger).toHaveFocus()
})

it('never reoffers an enabled level rejected by the managed model catalog', () => {
  render(
    <ReasoningEffortSelector
      option={option({
        enabled_reasoning_efforts: ['low', 'max'],
        supported_reasoning_efforts: ['low', 'high'],
      })}
      value="max"
      onChange={vi.fn()}
    />
  )
  fireEvent.click(screen.getByRole('button', { name: 'Reasoning effort' }))
  expect(screen.queryByRole('button', { name: 'Maximum' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Low' })).toBeTruthy()
})

it('hides the selector when all levels are disabled', () => {
  const { container } = render(
    <ReasoningEffortSelector
      option={option({ enabled_reasoning_efforts: [] })}
      value="high"
      onChange={vi.fn()}
    />
  )
  expect(container.firstChild).toBeNull()
})

it("ArrowUp from the trigger focuses the last enabled level", () => {
  render(<ReasoningEffortSelector option={option({ enabled_reasoning_efforts: ["low", "high"] })} value="low" onChange={vi.fn()} />);
  const trigger = screen.getByRole("button", { name: "Reasoning effort" });
  fireEvent.click(trigger);
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "ArrowUp" });
  expect(screen.getByRole("button", { name: "High" })).toHaveFocus();
});

it("renders a one-click Thinking toggle for binary domestic and custom models", () => {
  const onChange = vi.fn();
  const { rerender } = render(
    <ReasoningEffortSelector
      option={option({ provider: "deepseek", model: "deepseek-chat" })}
      value={null}
      onChange={onChange}
    />,
  );
  const toggle = screen.getByRole("button", { name: "Reasoning effort" });
  expect(toggle.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(toggle);
  expect(onChange).toHaveBeenLastCalledWith("high");

  rerender(
    <ReasoningEffortSelector
      option={option({ provider: "deepseek", model: "deepseek-chat" })}
      value="high"
      onChange={onChange}
    />,
  );
  expect(
    screen.getByRole("button", { name: "Reasoning effort" }).getAttribute("aria-pressed"),
  ).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Reasoning effort" }));
  expect(onChange).toHaveBeenLastCalledWith("minimal");
});

it("shows DeepSeek Flash thinking as on by default and turns it off on the first click", () => {
  const onChange = vi.fn();
  const { rerender } = render(
    <ReasoningEffortSelector
      option={option({ provider: "deepseek", model: "deepseek-flash" })}
      value={null}
      onChange={onChange}
    />,
  );
  const toggle = screen.getByRole("button", { name: "Reasoning effort" });
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(toggle);
  expect(onChange).toHaveBeenLastCalledWith("minimal");

  rerender(
    <ReasoningEffortSelector
      option={option({ provider: "deepseek", model: "deepseek-flash" })}
      value="minimal"
      onChange={onChange}
    />,
  );
  expect(
    screen.getByRole("button", { name: "Reasoning effort" }).getAttribute("aria-pressed"),
  ).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: "Reasoning effort" }));
  expect(onChange).toHaveBeenLastCalledWith("high");
});

it("aligns default-on toggle state so models enabled by default turn off on a single click", () => {
  const onChange = vi.fn();
  const { rerender } = render(
    <ReasoningEffortSelector
      option={option({
        provider: "deepseek",
        model: "deepseek-reasoner",
        reasoning_control: {
          mode: "toggle",
          off_value: "minimal",
          on_value: "high",
          default_on: true,
        },
      })}
      value={null}
      onChange={onChange}
    />,
  );
  const toggle = screen.getByRole("button", { name: "Reasoning effort" });
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(toggle);
  expect(onChange).toHaveBeenLastCalledWith("minimal");

  // Configured default reasoning_effort="high" also defaults ON when value is null.
  rerender(
    <ReasoningEffortSelector
      option={option({
        provider: "deepseek",
        model: "deepseek-chat",
        reasoning_effort: "high",
      })}
      value={null}
      onChange={onChange}
    />,
  );
  const configuredToggle = screen.getByRole("button", { name: "Reasoning effort" });
  expect(configuredToggle.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(configuredToggle);
  expect(onChange).toHaveBeenLastCalledWith("minimal");
});

it("emits wire-valid values from the MiniMax-M3 Thinking toggle that survive pre-send validation", () => {
  for (const m3Option of [
    option({
      provider: "minimax",
      model: "MiniMax-M3",
      reasoning_control: {
        mode: "toggle",
        off_value: "none",
        on_value: "high",
        default_on: false,
      },
    }),
    option({ provider: "minimax", model: "MiniMax-M3" }),
  ]) {
    const onChange = vi.fn();
    const { rerender, unmount } = render(
      <ReasoningEffortSelector option={m3Option} value={null} onChange={onChange} />,
    );
    const toggle = screen.getByRole("button", { name: "Reasoning effort" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");

    // Click ON -> emits "high" and survives effectiveReasoningEffort / dropUnvalidatedReasoningEffort.
    fireEvent.click(toggle);
    expect(onChange).toHaveBeenLastCalledWith("high");
    expect(effectiveReasoningEffort(m3Option, "high")).toBe("high");
    expect(
      dropUnvalidatedReasoningEffort({ reasoning_effort: "high" }, m3Option),
    ).toEqual({ reasoning_effort: "high" });

    // Re-render with "high" -> shows active, clicking OFF emits "none" and survives validation.
    rerender(
      <ReasoningEffortSelector option={m3Option} value="high" onChange={onChange} />,
    );
    expect(
      screen.getByRole("button", { name: "Reasoning effort" }).getAttribute("aria-pressed"),
    ).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Reasoning effort" }));
    expect(onChange).toHaveBeenLastCalledWith("none");
    expect(effectiveReasoningEffort(m3Option, "none")).toBe("none");
    unmount();
  }
});
