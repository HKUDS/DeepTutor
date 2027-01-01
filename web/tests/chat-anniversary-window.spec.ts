import { describe, expect, it } from "vitest";
import {
  ANNIVERSARY_CONFETTI_PIECES,
  ANNIVERSARY_WINDOW_END,
  ANNIVERSARY_WINDOW_START,
  isAnniversaryActive,
} from "@/features/chat/model/anniversary";

describe("isAnniversaryActive", () => {
  it("declares the 2026-12-28 to 2027-01-11 local date window", () => {
    expect(ANNIVERSARY_WINDOW_START).toEqual({ year: 2026, month: 12, day: 28 });
    expect(ANNIVERSARY_WINDOW_END).toEqual({ year: 2027, month: 1, day: 11 });
  });

  it("is active across the inclusive start, year boundary, and inclusive end dates", () => {
    expect(isAnniversaryActive(new Date(2026, 11, 28, 0, 0, 0, 0))).toBe(true);
    expect(isAnniversaryActive(new Date(2026, 11, 31, 23, 59, 59, 999))).toBe(true);
    expect(isAnniversaryActive(new Date(2027, 0, 1, 0, 0, 0, 0))).toBe(true);
    expect(isAnniversaryActive(new Date(2027, 0, 11, 23, 59, 59, 999))).toBe(true);
  });

  it("is inactive immediately before the start and after the end date", () => {
    expect(isAnniversaryActive(new Date(2026, 11, 27, 23, 59, 59, 999))).toBe(false);
    expect(isAnniversaryActive(new Date(2027, 0, 12, 0, 0, 0, 0))).toBe(false);
    expect(isAnniversaryActive(new Date(2026, 6, 1, 12, 0, 0, 0))).toBe(false);
    expect(isAnniversaryActive(new Date(Number.NaN))).toBe(false);
  });

  it("ships a deterministic 34-piece confetti table split into far and near layers", () => {
    expect(ANNIVERSARY_CONFETTI_PIECES).toHaveLength(34);
    const far = ANNIVERSARY_CONFETTI_PIECES.filter((piece) => piece.layer === "far");
    const near = ANNIVERSARY_CONFETTI_PIECES.filter((piece) => piece.layer === "near");
    expect(far).toHaveLength(16);
    expect(near).toHaveLength(18);
    expect(new Set(ANNIVERSARY_CONFETTI_PIECES.map((piece) => piece.id)).size).toBe(34);
  });
});
