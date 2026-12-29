import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch,
}));

import { useScopedUploadPolicy } from "@/hooks/useScopedUploadPolicy";
import { DEFAULT_UPLOAD_POLICY } from "@/lib/knowledge-helpers";

const answer = (extensions: string[], parse_engine: string | null) => ({
  ok: true,
  json: async () => ({ extensions, accept: extensions.join(","), max_file_size_bytes: 9, parse_engine }),
});

beforeEach(() => {
  apiFetch.mockReset();
});

it("uses the global policy without asking when the KB has no parser of its own", () => {
  const { result } = renderHook(() => useScopedUploadPolicy(DEFAULT_UPLOAD_POLICY, { parseEngine: "" }));
  expect(result.current).toBe(DEFAULT_UPLOAD_POLICY);
  expect(apiFetch).not.toHaveBeenCalled();
});

it("follows the chosen parser and drops an answer for the previous one", async () => {
  let finishDocling = (_value: unknown) => {};
  apiFetch.mockImplementation((url: string) =>
    url.includes("docling")
      ? new Promise((resolve) => { finishDocling = resolve; })
      : Promise.resolve(answer([".pdf"], "pymupdf4llm")),
  );
  const { result, rerender } = renderHook(
    ({ parseEngine }) => useScopedUploadPolicy(DEFAULT_UPLOAD_POLICY, { parseEngine }),
    { initialProps: { parseEngine: "docling" } },
  );
  rerender({ parseEngine: "pymupdf4llm" });
  await waitFor(() => expect(result.current.extensions).toEqual([".pdf"]));
  await act(async () => finishDocling(answer([".doc"], "docling")));
  expect(result.current.extensions).toEqual([".pdf"]);
});

it("keeps images for a KB that follows the global parser", async () => {
  apiFetch.mockResolvedValue(answer([".pdf"], null));
  const { result } = renderHook(() => useScopedUploadPolicy(DEFAULT_UPLOAD_POLICY, { kbName: "课件" }));
  await waitFor(() => expect(result.current.max_file_size_bytes).toBe(9));
  expect(result.current.extensions).toContain(".png");
  expect(apiFetch.mock.calls[0][0]).toContain(`kb_name=${encodeURIComponent("课件")}`);
});
