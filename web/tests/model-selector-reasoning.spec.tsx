import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import ModelSelector from "@/components/chat/home/ModelSelector";
import type { LLMOption } from "@/lib/llm-options";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const deepseekOption: LLMOption = {
  profile_id: "p-ds",
  profile_name: "DeepSeek",
  model_id: "m-ds",
  model_name: "deepseek-flash",
  model: "deepseek-flash",
  provider: "deepseek",
  provider_label: "DeepSeek",
  is_active_default: true,
};

const gpt5Option: LLMOption = {
  profile_id: "p-oa",
  profile_name: "OpenAI",
  model_id: "m-oa",
  model_name: "gpt-5.2",
  model: "gpt-5.2",
  provider: "openai",
  provider_label: "OpenAI",
  is_active_default: false,
  supported_reasoning_efforts: ["low", "medium", "high"],
};

const plainOption: LLMOption = {
  profile_id: "p-plain",
  profile_name: "OpenAI",
  model_id: "m-plain",
  model_name: "gpt-4o",
  model: "gpt-4o",
  provider: "openai",
  provider_label: "OpenAI",
  is_active_default: false,
  declared_reasoning: false,
};

it("opens a side flyout with the deep-thinking switch when hovering a toggle model", () => {
  const onChange = vi.fn();
  const onSelectReasoning = vi.fn();

  render(
    <ModelSelector
      options={[deepseekOption, plainOption]}
      activeDefault={{ profile_id: "p-ds", model_id: "m-ds" }}
      value={{ profile_id: "p-ds", model_id: "m-ds" }}
      loading={false}
      error={false}
      onChange={onChange}
      onSelectReasoning={onSelectReasoning}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "Select model" }));
  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "deepseek-flash | DeepSeek" }),
  );

  const toggle = screen.getByRole("switch", { name: "Reasoning effort" });
  expect(toggle).toHaveAttribute("aria-checked", "true");
  expect(toggle.textContent).toContain("reasoning.toggle.label");

  fireEvent.click(toggle);
  expect(onSelectReasoning).toHaveBeenCalledWith(
    { profile_id: "p-ds", model_id: "m-ds" },
    "minimal",
  );
  expect(onChange).not.toHaveBeenCalled();
});

it("clears the reasoning flyout when the trigger closes and reopens the menu", () => {
  render(
    <ModelSelector
      options={[deepseekOption]}
      activeDefault={{ profile_id: "p-ds", model_id: "m-ds" }}
      value={null}
      loading={false}
      error={false}
      onChange={vi.fn()}
      onSelectReasoning={vi.fn()}
    />,
  );

  const trigger = screen.getByRole("button", { name: "Select model" });
  fireEvent.click(trigger);
  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "deepseek-flash | DeepSeek" }),
  );
  expect(screen.getByRole("switch", { name: "Reasoning effort" })).toBeInTheDocument();

  fireEvent.click(trigger);
  fireEvent.click(trigger);
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  expect(screen.queryByRole("switch", { name: "Reasoning effort" })).toBeNull();
});

it("opens a side flyout with effort levels for multi-level reasoning models", () => {
  const onSelectReasoning = vi.fn();

  render(
    <ModelSelector
      options={[deepseekOption, gpt5Option]}
      activeDefault={{ profile_id: "p-ds", model_id: "m-ds" }}
      value={{ profile_id: "p-ds", model_id: "m-ds" }}
      loading={false}
      error={false}
      onChange={vi.fn()}
      onSelectReasoning={onSelectReasoning}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "Select model" }));
  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "gpt-5.2 | OpenAI" }),
  );

  fireEvent.click(screen.getByRole("button", { name: "High" }));
  expect(onSelectReasoning).toHaveBeenCalledWith(
    { profile_id: "p-oa", model_id: "m-oa" },
    "high",
  );
});

it("does not open a flyout for non-reasoning models", () => {
  render(
    <ModelSelector
      options={[plainOption]}
      activeDefault={{ profile_id: "p-plain", model_id: "m-plain" }}
      value={{ profile_id: "p-plain", model_id: "m-plain" }}
      loading={false}
      error={false}
      onChange={vi.fn()}
      onSelectReasoning={vi.fn()}
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "Select model" }));
  fireEvent.mouseEnter(
    screen.getByRole("button", { name: "gpt-4o | OpenAI" }),
  );

  expect(
    screen.queryByRole("region", { name: "Reasoning effort" }),
  ).toBeNull();
});
