import { describe, expect, it, vi } from "vitest";

import {
  RELOAD_GUARD_MS,
  RELOAD_KEY,
  type ReloadWindow,
  installChunkReload,
} from "@/components/coco/ChunkReloadScript";

type Listener = (event: unknown) => void;

function fakeWindow(stored: string | null = null, now = 100_000) {
  const listeners: Record<string, Listener> = {};
  const storage = new Map<string, string>();
  if (stored !== null) storage.set(RELOAD_KEY, stored);
  const reload = vi.fn();
  const win = {
    addEventListener: (type: string, fn: Listener) => {
      listeners[type] = fn;
    },
    sessionStorage: {
      getItem: (k: string) => storage.get(k) ?? null,
      setItem: (k: string, v: string) => storage.set(k, v),
    },
    location: { reload },
    Date: { now: () => now },
  };
  installChunkReload(
    win as unknown as ReloadWindow,
    RELOAD_KEY,
    RELOAD_GUARD_MS,
  );
  return { listeners, storage, reload };
}

const chunkScript = {
  tagName: "SCRIPT",
  src: "http://x/_next/static/chunks/2379-abc.js",
};

describe("reload once when a script chunk fails", () => {
  it("reloads on a failed _next script", () => {
    const { listeners, reload, storage } = fakeWindow();
    listeners.error({ target: chunkScript });
    expect(reload).toHaveBeenCalledOnce();
    expect(storage.get(RELOAD_KEY)).toBe("100000");
  });

  it("reloads on ChunkLoadError rejections", () => {
    const { listeners, reload } = fakeWindow();
    listeners.unhandledrejection({
      reason: { name: "ChunkLoadError", message: "x" },
    });
    expect(reload).toHaveBeenCalledOnce();
  });

  it("reloads on uncaught 'Loading chunk' errors", () => {
    const { listeners, reload } = fakeWindow();
    listeners.error({
      error: { name: "Error", message: "Loading chunk 2379 failed." },
    });
    expect(reload).toHaveBeenCalledOnce();
  });

  it("ignores other errors and other scripts", () => {
    const { listeners, reload } = fakeWindow();
    listeners.error({ error: new Error("boom") });
    listeners.error({
      target: { tagName: "SCRIPT", src: "http://cdn/other.js" },
    });
    listeners.error({
      target: { tagName: "IMG", src: "http://x/_next/static/a.png" },
    });
    listeners.unhandledrejection({ reason: new Error("network") });
    expect(reload).not.toHaveBeenCalled();
  });

  it("does not loop: no second reload within the guard window", () => {
    const { listeners, reload } = fakeWindow(
      String(100_000 - RELOAD_GUARD_MS + 1),
    );
    listeners.error({ target: chunkScript });
    expect(reload).not.toHaveBeenCalled();
  });

  it("the inlined source runs on its own", () => {
    const listeners: Record<string, Listener> = {};
    const reload = vi.fn();
    const win = {
      addEventListener: (type: string, fn: Listener) => {
        listeners[type] = fn;
      },
      sessionStorage: { getItem: () => null, setItem: () => undefined },
      location: { reload },
      Date,
    };
    new Function(
      "window",
      `(${installChunkReload.toString()})(window, "k", 1000);`,
    )(win);
    listeners.error({ target: chunkScript });
    expect(reload).toHaveBeenCalledOnce();
  });

  it("reloads again once the guard window has passed", () => {
    const { listeners, reload } = fakeWindow(
      String(100_000 - RELOAD_GUARD_MS - 1),
    );
    listeners.error({ target: chunkScript });
    expect(reload).toHaveBeenCalledOnce();
  });
});
