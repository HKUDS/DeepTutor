import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
const listCategories = vi.fn();

vi.mock("@/lib/api", () => ({
  apiFetch: (...args: unknown[]) => apiFetch(...args),
  apiUrl: (path: string) => path,
}));
vi.mock("@/lib/notebook-api", () => ({
  listCategories: () => listCategories(),
}));

import { usePinnedTags } from "@/components/coco/bank/usePinnedTags";

const json = (body: unknown, ok = true, status = 200) =>
  Promise.resolve({ ok, status, json: () => Promise.resolve(body) });

function serverWith(pinned: number[], failPut = false) {
  apiFetch.mockImplementation((_url: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      if (failPut) return json({}, false, 503);
      return json(JSON.parse(String(init.body)));
    }
    return json({ pinned });
  });
}

describe("usePinnedTags", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    listCategories.mockReset();
  });

  it("loads the account's pins", async () => {
    serverWith([4, 2]);
    const { result } = renderHook(() => usePinnedTags());
    await waitFor(() => expect(result.current.pinnedIds).toEqual([4, 2]));
  });

  it("saves a toggle to the server", async () => {
    serverWith([4]);
    const { result } = renderHook(() => usePinnedTags());
    await waitFor(() => expect(result.current.pinnedIds).toEqual([4]));
    act(() => result.current.toggle(7));
    await waitFor(() => expect(result.current.pinnedIds).toEqual([4, 7]));
    const put = apiFetch.mock.calls.find(([, init]) => init?.method === "PUT");
    expect(JSON.parse(put?.[1].body)).toEqual({ pinned: [4, 7] });
  });

  it("rolls back and explains when saving fails", async () => {
    serverWith([4], true);
    const { result } = renderHook(() => usePinnedTags());
    await waitFor(() => expect(result.current.pinnedIds).toEqual([4]));
    act(() => result.current.toggle(4));
    await waitFor(() => expect(result.current.error).toContain("503"));
    expect(result.current.pinnedIds).toEqual([4]);
  });

  it("pins a tag she just created", async () => {
    serverWith([1]);
    listCategories.mockResolvedValue([
      { id: 1, name: "旧" },
      { id: 9, name: "易错题" },
    ]);
    const { result } = renderHook(() => usePinnedTags());
    await waitFor(() => expect(result.current.pinnedIds).toEqual([1]));
    act(() => result.current.pinWhenCreated(" 易错题 "));
    await waitFor(() => expect(result.current.pinnedIds).toEqual([1, 9]));
  });

  it("shows every tag (null) when pins cannot be read", async () => {
    apiFetch.mockImplementation(() => json({}, false, 403));
    const { result } = renderHook(() => usePinnedTags());
    await waitFor(() => expect(apiFetch).toHaveBeenCalled());
    expect(result.current.pinnedIds).toBeNull();
  });
});
