import { beforeEach, expect, it, vi } from "vitest";
import {
  changedResearchMarker,
  clearResearchMarkers,
  holdOpenResearch,
  openResearchMarkers,
  removeResearchMarker,
  researchHolds,
  resetResearchHolds,
  storeResearchMarker,
} from "@/lib/research-submissions";
import { updateRecoveryPrincipal } from "@/lib/recovery-principal";

const marker = (submissionId: string, sessionId = "s1") => ({
  submissionId, sessionId, outlineId: "2", createdAt: 1, priorRuns: 0,
});
const signIn = (user_id: string) =>
  updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id } as never);

beforeEach(() => {
  localStorage.clear();
  resetResearchHolds();
  signIn("ann");
});

it("keeps one account's research from another's", () => {
  expect(storeResearchMarker(marker("a"))).toBe(true);
  signIn("bob");
  expect(openResearchMarkers("s1")).toEqual([]);
  signIn("ann");
  expect(openResearchMarkers("s1")).toEqual([marker("a")]);
});

it("does not mix conversations whose ids share a beginning", () => {
  storeResearchMarker(marker("a", "s1"));
  storeResearchMarker(marker("b", "s10"));
  clearResearchMarkers("s1");
  expect(openResearchMarkers("s1")).toEqual([]);
  expect(openResearchMarkers("s10")).toHaveLength(1);
});

it("reports a marker that did not stay written", () => {
  const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => undefined);
  expect(storeResearchMarker(marker("a"))).toBe(false);
  write.mockRestore();
});

it("holds an outline for as long as a start is on record", () => {
  expect(holdOpenResearch("s1")).toBe(false);
  storeResearchMarker(marker("b"));
  expect(holdOpenResearch("s1")).toBe(true);
  expect(researchHolds("s1")).toEqual({ "2": "unconfirmed" });
  removeResearchMarker(marker("b"));
  expect(openResearchMarkers("s1")).toEqual([]);
});

it("ignores unreadable entries and other accounts' changes", () => {
  storeResearchMarker(marker("a"));
  const key = localStorage.key(0)!;
  const newValue = localStorage.getItem(key);
  expect(changedResearchMarker(new StorageEvent("storage", { key, newValue }))).toEqual(marker("a"));
  signIn("bob");
  expect(changedResearchMarker(new StorageEvent("storage", { key, newValue }))).toBeNull();
  signIn("ann");
  localStorage.setItem(key, "{broken");
  expect(openResearchMarkers("s1")).toEqual([]);
});
