import { describe, expect, it } from "vitest";

import {
  DEFAULT_LATITUDE,
  applyCircadianGrade,
  circadianGradeAt,
  gradeColorForWarmth,
  latitudeForTimeZone,
  solarIntensityAt,
} from "@/lib/circadian";

const PARIS = 48.85;
const EQUINOX = new Date(2026, 2, 20, 12, 30);

function at(hour: number, minute = 0): Date {
  const date = new Date(EQUINOX);
  date.setHours(hour, minute, 0, 0);
  return date;
}

describe("circadian solar curve", () => {
  it("falls back to a plausible latitude for unknown time zones", () => {
    expect(latitudeForTimeZone("Europe/Paris")).toBeCloseTo(48.85);
    expect(latitudeForTimeZone("America/New_York")).toBeCloseTo(40.71);
    expect(latitudeForTimeZone("Antarctica/McMurdo")).toBeCloseTo(-70);
    expect(latitudeForTimeZone("Unknown/Place")).toBe(DEFAULT_LATITUDE);
    expect(latitudeForTimeZone(null)).toBe(DEFAULT_LATITUDE);
  });

  it("peaks at solar noon and stays at zero overnight", () => {
    const noon = solarIntensityAt(at(12, 30), PARIS);
    const morning = solarIntensityAt(at(6, 0), PARIS);
    const night = solarIntensityAt(at(0, 0), PARIS);

    expect(noon).toBeCloseTo(1, 5);
    expect(morning).toBeGreaterThan(0);
    expect(morning).toBeLessThan(noon);
    expect(night).toBe(0);
  });

  it("lifts at midday and dims at night instead of switching palettes", () => {
    const noon = circadianGradeAt(at(12, 30), PARIS);
    const night = circadianGradeAt(at(2, 0), PARIS);

    expect(noon.lift).toBeCloseTo(0.08, 5);
    expect(noon.dim).toBeCloseTo(0, 5);
    expect(noon.solar).toBeCloseTo(1, 5);
    expect(night.lift).toBe(0);
    expect(night.dim).toBeCloseTo(0.08, 5);
    expect(night.opacity).toBeGreaterThan(noon.opacity);
    expect(night.color).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("mixes cool and warm grade colours in OKLab", () => {
    const cool = gradeColorForWarmth(-1);
    const warm = gradeColorForWarmth(1);
    const coolRgb = [1, 3, 5].map((index) => parseInt(cool.slice(index, index + 2), 16));
    const warmRgb = [1, 3, 5].map((index) => parseInt(warm.slice(index, index + 2), 16));

    expect(cool).toMatch(/^#[0-9a-f]{6}$/);
    expect(warm).toMatch(/^#[0-9a-f]{6}$/);
    expect(coolRgb[2]).toBeGreaterThan(coolRgb[0]);
    expect(warmRgb[0]).toBeGreaterThan(warmRgb[2]);
  });

  it("publishes the grade as CSS custom properties", () => {
    const root = document.documentElement;
    const grade = circadianGradeAt(at(2, 0), PARIS);

    applyCircadianGrade(root, grade);

    expect(root.style.getPropertyValue("--circadian-color")).toBe(grade.color);
    expect(root.style.getPropertyValue("--circadian-lift")).toBe("0.000");
    expect(root.style.getPropertyValue("--circadian-dim")).toBe("0.080");

    root.removeAttribute("style");
  });
});
