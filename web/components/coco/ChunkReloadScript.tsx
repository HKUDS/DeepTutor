/**
 * Reload the page once when a Next.js script chunk fails to load.
 *
 * The browser sometimes cannot read a chunk from its own disk cache
 * (net::ERR_CACHE_READ_FAILURE), and an open tab keeps old chunk names after
 * DeepTutor rebuilds; either way Next shows "This page couldn't load". One
 * reload fetches the chunk again. A timestamp in sessionStorage stops a
 * reload loop when the chunk really is gone.
 *
 * Server Component: the script is inlined into the SSR HTML so it is
 * listening before the app's own chunks load (see ThemeScript).
 */

export const RELOAD_KEY = "coco-chunk-reload-at";
export const RELOAD_GUARD_MS = 30_000;

/** The window, with its Date (passed in so tests can fix the clock). */
export type ReloadWindow = Window & { Date: DateConstructor };

/**
 * Self-contained: it is inlined with Function#toString, so it must not use
 * anything from module scope; every value comes in as an argument.
 */
export function installChunkReload(
  win: ReloadWindow,
  key: string,
  guardMs: number,
): void {
  function isChunkError(error: unknown): boolean {
    if (!error || typeof error !== "object") return false;
    const e = error as { name?: unknown; message?: unknown };
    return (
      e.name === "ChunkLoadError" ||
      /Loading (CSS )?chunk [^ ]+ failed/.test(String(e.message ?? ""))
    );
  }

  function isChunkScript(target: unknown): boolean {
    if (!target || typeof target !== "object") return false;
    const t = target as { tagName?: unknown; src?: unknown };
    return (
      t.tagName === "SCRIPT" &&
      String(t.src ?? "").indexOf("/_next/static/") !== -1
    );
  }

  function reloadOnce(): void {
    try {
      const now = win.Date.now();
      const last = Number(win.sessionStorage.getItem(key) || 0);
      if (now - last < guardMs) return;
      win.sessionStorage.setItem(key, String(now));
    } catch {
      return; // no sessionStorage: never risk a reload loop
    }
    win.location.reload();
  }

  win.addEventListener(
    "error",
    (event: Event) => {
      const e = event as ErrorEvent;
      if (isChunkScript(e.target) || isChunkError(e.error)) reloadOnce();
    },
    true,
  );
  win.addEventListener("unhandledrejection", (event: PromiseRejectionEvent) => {
    if (isChunkError(event.reason)) reloadOnce();
  });
}

export default function ChunkReloadScript() {
  const script = `(${installChunkReload.toString()})(window, ${JSON.stringify(
    RELOAD_KEY,
  )}, ${RELOAD_GUARD_MS});`;
  return (
    <script
      dangerouslySetInnerHTML={{ __html: script }}
      suppressHydrationWarning
    />
  );
}
