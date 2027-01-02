import { afterEach, expect, it, vi } from "vitest";

import { deleteMessage } from "@/lib/session-api";

afterEach(() => {
  vi.unstubAllGlobals();
});

it("passes the detached tutor threads through to the caller", async () => {
  const fetchMock = vi.fn(async () =>
    Response.json({
      deleted: true,
      detached_thread_ids: ["thread-1", "thread-2"],
      deleted_message_ids: [7, 8],
    }),
  );
  vi.stubGlobal("fetch", fetchMock);

  await expect(deleteMessage("session-1", 7)).resolves.toEqual({
    detachedThreadIds: ["thread-1", "thread-2"],
    deletedMessageIds: [7, 8],
  });
  expect(fetchMock).toHaveBeenCalledWith(
    expect.stringContaining("/api/sessions/session-1/messages/7"),
    expect.objectContaining({ method: "DELETE" }),
  );
});

it("keeps PocketBase string message ids", async () => {
  const fetchMock = vi.fn(async () =>
    Response.json({
      deleted: true,
      detached_thread_ids: [],
      deleted_message_ids: ["pb_user", "pb_assistant"],
    }),
  );
  vi.stubGlobal("fetch", fetchMock);

  await expect(deleteMessage("session-1", "pb_user")).resolves.toEqual({
    detachedThreadIds: [],
    deletedMessageIds: ["pb_user", "pb_assistant"],
  });
  expect(fetchMock).toHaveBeenCalledWith(
    expect.stringContaining("/api/sessions/session-1/messages/pb_user"),
    expect.objectContaining({ method: "DELETE" }),
  );
});

it("returns no threads when an older server omits the list", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ deleted: true })),
  );

  await expect(deleteMessage("session-1", 7)).resolves.toEqual({
    detachedThreadIds: [],
    deletedMessageIds: [7],
  });
});

it("does not manufacture a deletion receipt when the server reports no deletion", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ deleted: false })));

  await expect(deleteMessage("session-1", 7)).resolves.toEqual({
    detachedThreadIds: [],
    deletedMessageIds: [],
  });
});
