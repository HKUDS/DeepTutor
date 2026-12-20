import { expect, it } from "vitest";

import { applyCircadianGrade, circadianGradeAt } from "@/lib/circadian";

const PARIS = 48.85;

it("publishes the circadian grade as CSS custom properties", () => {
  const root = document.documentElement;
  const grade = circadianGradeAt(new Date(2026, 2, 20, 2, 0), PARIS);

  applyCircadianGrade(root, grade);

  expect(root.style.getPropertyValue("--circadian-color")).toBe(grade.color);
  expect(root.style.getPropertyValue("--circadian-lift")).toBe("0.000");
  expect(root.style.getPropertyValue("--circadian-dim")).toBe("0.080");

  root.removeAttribute("style");
});
