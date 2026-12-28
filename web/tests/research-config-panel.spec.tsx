import React, { useEffect, useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import CapabilityConfigCard from "@/components/chat/home/CapabilityConfigCard";
import ResearchConfigPanel from "@/components/research/ResearchConfigPanel";
import {
  buildResearchWSConfig,
  createEmptyResearchConfig,
  validateResearchConfig,
  type DeepResearchFormConfig,
} from "@/lib/research-types";

const fixture = vi.hoisted(() => ({
  t: (key: string, values?: Record<string, unknown>) =>
    key.replace(/\{\{(\w+)\}\}/g, (_, name) => String(values?.[name] ?? "")),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: fixture.t }) }));

let latest: DeepResearchFormConfig;

/** Same wiring as the chat page: any edit takes the confirmation back. */
function Harness() {
  const [value, setValue] = useState(createEmptyResearchConfig());
  const [confirmed, setConfirmed] = useState(false);
  const { valid, errors } = validateResearchConfig(value);
  useEffect(() => {
    latest = value;
  }, [value]);
  return (
    <CapabilityConfigCard
      capability="deep_research"
      confirmed={confirmed}
      canConfirm={valid}
      validationErrors={Object.values(errors)}
      onConfirm={() => setConfirmed(true)}
    >
      <ResearchConfigPanel
        value={value}
        errors={errors}
        onChange={(next) => {
          setValue(next);
          setConfirmed(false);
        }}
      />
    </CapabilityConfigCard>
  );
}

const pick = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

afterEach(cleanup);

it("ties each missing value to its own field", () => {
  render(<Harness />);
  for (const label of ["Mode", "Depth"]) {
    expect(screen.getByLabelText(label)).toBeInvalid();
    expect(screen.getByLabelText(label)).toHaveAccessibleDescription("Required");
  }
  expect(screen.getByText(/Choose a mode\./)).toBeInTheDocument();
  expect(screen.getByText(/Choose a depth\./)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();

  pick("Mode", "report");
  expect(screen.getByLabelText("Mode")).not.toHaveAttribute("aria-invalid");
  expect(screen.getByLabelText("Mode")).not.toHaveAccessibleDescription();
  expect(screen.queryByText(/Choose a mode\./)).toBeNull();
  expect(screen.getByLabelText("Depth")).toBeInvalid();
  expect(screen.getByText(/Choose a depth\./)).toBeInTheDocument();
});

it("names the sliders and shows their contract range and value", () => {
  render(<Harness />);
  pick("Mode", "notes");
  pick("Depth", "manual");
  for (const [name, max] of [
    ["Sub-topics", "10"],
    ["Iterations", "8"],
  ]) {
    const slider = screen.getByRole("slider", { name });
    expect(slider).toHaveAttribute("min", "1");
    expect(slider).toHaveAttribute("max", max);
    expect(slider).toHaveValue("3");
    expect(screen.getByText(max)).toBeInTheDocument();
  }
});

it("says what each slider value does", () => {
  render(<Harness />);
  pick("Mode", "report");
  pick("Depth", "manual");
  const subtopics = screen.getByRole("slider", { name: "Sub-topics" });
  expect(subtopics).toHaveAccessibleDescription(/^Plans up to 3\./);
  fireEvent.change(subtopics, { target: { value: "6" } });
  expect(subtopics).toHaveAccessibleDescription(/^Plans up to 6\./);
  // Matches MIN_TOOL_BLOCK_ITERATIONS in the research pipeline.
  expect(
    screen.getByRole("slider", { name: "Iterations" }),
  ).toHaveAccessibleDescription(/at least 4/);
});

it("says next to a preset that research tools raise a low round limit", () => {
  render(<Harness />);
  const depth = screen.getByLabelText("Depth");
  for (const [preset, rounds] of [
    ["quick", 1],
    ["standard", 3],
  ] as const) {
    pick("Depth", preset);
    expect(depth).toHaveAccessibleDescription(
      new RegExp(`limited to ${rounds}\\. .*the limit rises to 4\\. .*varies`),
    );
  }
  // Deep already allows more than 4; Manual explains it on its own slider.
  for (const preset of ["deep", "manual"]) {
    pick("Depth", preset);
    expect(depth).not.toHaveAccessibleDescription();
  }
});

it("asks for confirmation again after a confirmed slider changes", () => {
  render(<Harness />);
  pick("Mode", "notes");
  pick("Depth", "manual");
  fireEvent.change(screen.getByRole("slider", { name: "Sub-topics" }), {
    target: { value: "4" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
  expect(screen.getByRole("button", { name: "Confirmed" })).toBeDisabled();

  fireEvent.change(screen.getByRole("slider", { name: "Sub-topics" }), {
    target: { value: "5" },
  });
  expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled();
  expect(buildResearchWSConfig(latest)).toEqual({
    mode: "notes",
    depth: "manual",
    manual_subtopics: 5,
  });
});
