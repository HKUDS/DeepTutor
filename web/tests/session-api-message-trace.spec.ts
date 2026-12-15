import { afterEach, expect, it, vi } from "vitest";

import { getMessageTrace } from "@/lib/session-api";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("requests an opaque PocketBase message id without numeric coercion", async () => {
  const fetchMock = vi.fn(async () =>
    Response.json({
      session_id: "session-1",
      message_id: "pb0001",
      turn_id: "turn-1",
      events: [],
      total: 0,
      last_seq: 0,
      next_seq: null,
      complete: true,
    }),
  );
  vi.stubGlobal("fetch", fetchMock);

  const page = await getMessageTrace("session-1", "pb0001", 7);

  expect(page.message_id).toBe("pb0001");
  expect(fetchMock).toHaveBeenCalledWith(
    expect.stringContaining(
      "/api/sessions/session-1/messages/pb0001/events?after_seq=7",
    ),
    expect.objectContaining({ cache: "no-store" }),
  );
});
