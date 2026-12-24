import { afterEach, beforeEach, expect, test, vi } from "vitest";

const fixture = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: (...args: unknown[]) => fixture.fetch(...args),
}));

import { exportNotebookEntries } from "@/lib/notebook-api";

beforeEach(() => {
  fixture.fetch.mockResolvedValue(new Response("question\n", { status: 200 }));
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  fixture.fetch.mockReset();
});

function requestedUrl(): URL {
  return new URL(fixture.fetch.mock.calls[0][0] as string, "http://deeptutor.test");
}

test("exports everything the current filter matches, not just the page", async () => {
  await exportNotebookEntries("xlsx", {
    mistakes_only: true,
    is_correct: false,
    search: "equation",
    sort: "oldest",
    limit: 60,
    offset: 120,
  });

  const url = requestedUrl();
  expect(url.pathname).toBe("/api/question-notebook/entries/export");
  expect(url.searchParams.get("format")).toBe("xlsx");
  expect(url.searchParams.get("mistakes_only")).toBe("true");
  expect(url.searchParams.get("is_correct")).toBe("false");
  expect(url.searchParams.get("search")).toBe("equation");
  expect(url.searchParams.has("limit")).toBe(false);
  expect(url.searchParams.has("offset")).toBe(false);
});

test("a selection exports only the selected ids", async () => {
  await exportNotebookEntries("csv", { mistakes_only: true, search: "x" }, [4, 9]);

  const url = requestedUrl();
  expect(url.searchParams.get("ids")).toBe("4,9");
  expect(url.searchParams.get("format")).toBe("csv");
  expect(url.searchParams.has("search")).toBe(false);
});

test("a failed export reports the status instead of downloading", async () => {
  fixture.fetch.mockResolvedValue(new Response("", { status: 422 }));

  await expect(exportNotebookEntries("md")).rejects.toThrow("422");
});
