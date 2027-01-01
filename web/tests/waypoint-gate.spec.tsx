import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { WaypointGate } from "@/components/space/learning/WaypointGate";
import type { NextStep } from "@/lib/learning-api";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, vars: Record<string, unknown> = {}) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(vars[name])),
  }),
}));

describe("current objective", () => {
  const step = {
    knowledge_point_id: "kp", knowledge_point_name: "Budget", status: "learning",
    gate: "quantitative", mastery: 0.79, threshold: 0.9,
  } as NextStep;

  it("shows where the objective stands against its threshold", () => {
    const { container } = render(<WaypointGate step={step} />);
    expect(container.textContent).toContain("79% / 90%");
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("79");
  });

  it("does not show quiz accuracy as progress toward an explanation", () => {
    const { container } = render(<WaypointGate step={{ ...step, gate: "qualitative" }} />);
    expect(container.textContent).not.toContain("%");
    expect(container.textContent).toContain("Explanation still open");
  });

  it("disappears when there is no objective left", () => {
    const { container } = render(<WaypointGate step={{ ...step, knowledge_point_id: "" }} />);
    expect(container.textContent).toBe("");
  });
});
