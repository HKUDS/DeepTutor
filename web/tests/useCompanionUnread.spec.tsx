import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  __resetCompanionUnreadStoreForTest,
  formatUnreadBadge,
  useCompanionUnread,
} from "@/hooks/useCompanionUnread";

const api = vi.hoisted(() => ({
  getUnread: vi.fn(),
  markRead: vi.fn(),
}));

vi.mock("@/lib/partners-api", () => ({
  getCompanionUnread: api.getUnread,
  markCompanionRead: api.markRead,
  companionUnreadStreamUrl: () => "/api/partners/companion/unread/stream",
}));

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  url: string;
  listeners: Record<string, Array<(event: MessageEvent) => void>> = {};
  onerror: ((ev: Event) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (event: MessageEvent) => void) {
    this.listeners[type] = this.listeners[type] || [];
    this.listeners[type].push(cb);
  }

  emit(type: string, data: unknown) {
    for (const cb of this.listeners[type] || []) {
      cb({ data: JSON.stringify(data) } as MessageEvent);
    }
  }

  close() {
    this.closed = true;
  }
}

beforeEach(() => {
  vi.clearAllMocks();
  FakeEventSource.instances = [];
  __resetCompanionUnreadStoreForTest();
  vi.stubGlobal("EventSource", FakeEventSource);
  api.getUnread.mockResolvedValue({
    companion_id: "my-companion",
    unread_count: 2,
    last_proactive_at: "2026-12-07T20:00:00Z",
    has_delivery_failure: false,
  });
  api.markRead.mockResolvedValue({ ok: true, unread_count: 0, cleared_count: 2 });
});

afterEach(() => {
  cleanup();
  __resetCompanionUnreadStoreForTest();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("formats unread badge numbers cleanly (0 hidden, 1..99 numeric, >99 capped at 99+)", () => {
  expect(formatUnreadBadge(0)).toBeNull();
  expect(formatUnreadBadge(-3)).toBeNull();
  expect(formatUnreadBadge(1)).toBe("1");
  expect(formatUnreadBadge(99)).toBe("99");
  expect(formatUnreadBadge(100)).toBe("99+");
});

it("fetches initial unread count, applies SSE increments, and optimistically clears on markRead", async () => {
  const { result } = renderHook(() => useCompanionUnread());

  await waitFor(() => expect(result.current.unreadCount).toBe(2));
  expect(result.current.badgeLabel).toBe("2");
  expect(FakeEventSource.instances).toHaveLength(1);

  act(() => {
    FakeEventSource.instances[0].emit("unread_updated", {
      companion_id: "my-companion",
      unread_count: 5,
      has_delivery_failure: true,
    });
  });

  expect(result.current.unreadCount).toBe(5);
  expect(result.current.badgeLabel).toBe("5");
  expect(result.current.hasDeliveryFailure).toBe(true);

  await act(async () => {
    await result.current.markRead();
  });

  expect(api.markRead).toHaveBeenCalledWith("my-companion", "web");
  expect(result.current.unreadCount).toBe(0);
  expect(result.current.badgeLabel).toBeNull();
});

it("reconnects EventSource after an error", async () => {
  vi.useFakeTimers();
  renderHook(() => useCompanionUnread());

  expect(FakeEventSource.instances).toHaveLength(1);
  act(() => {
    FakeEventSource.instances[0].onerror?.(new Event("error"));
  });
  expect(FakeEventSource.instances[0].closed).toBe(true);

  act(() => {
    vi.advanceTimersByTime(2_100);
  });
  expect(FakeEventSource.instances).toHaveLength(2);
});
