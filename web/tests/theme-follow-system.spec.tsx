import { readFileSync } from "node:fs";
import path from "node:path";

import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ThemeScript from "@/components/ThemeScript";
import {
  THEME_STORAGE_KEY,
  initializeTheme,
  setTheme,
  subscribeToThemeChanges,
} from "@/lib/theme";

type SchemeListener = (event: { matches: boolean; media: string }) => void;

function installColorScheme(initialDark: boolean) {
  let dark = initialDark;
  const listeners = new Set<SchemeListener>();
  const query = "(prefers-color-scheme: dark)";
  const media = {
    get matches() {
      return dark;
    },
    media: query,
    onchange: null as ((event: { matches: boolean; media: string }) => void) | null,
    addListener(listener: SchemeListener) {
      listeners.add(listener);
    },
    removeListener(listener: SchemeListener) {
      listeners.delete(listener);
    },
    addEventListener(_type: string, listener: SchemeListener) {
      listeners.add(listener);
    },
    removeEventListener(_type: string, listener: SchemeListener) {
      listeners.delete(listener);
    },
    dispatchEvent() {
      return false;
    },
    listenerCount() {
      return listeners.size;
    },
    setDark(next: boolean) {
      dark = next;
      const event = { matches: next, media: query };
      for (const listener of [...listeners]) listener(event);
    },
  };

  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: (requested: string) =>
      requested === query
        ? media
        : {
            matches: false,
            media: requested,
            onchange: null,
            addListener() {},
            removeListener() {},
            addEventListener() {},
            removeEventListener() {},
            dispatchEvent() {
              return false;
            },
          },
  });

  return media;
}

function runThemeScript() {
  const view = render(<ThemeScript />);
  const code = view.container.querySelector("script")?.textContent ?? "";
  expect(code).not.toBe("");
  new Function(code)();
  view.unmount();
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.className = "";
  delete document.documentElement.dataset.desktopFrame;
  vi.restoreAllMocks();
});

describe("system theme follows the OS", () => {
  it("does not persist the first-visit fallback and updates when the OS scheme changes", () => {
    const media = installColorScheme(false);

    expect(initializeTheme()).toBe("snow");
    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();

    media.setDark(true);

    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
  });

  it("keeps an explicit theme when the OS scheme changes", () => {
    const media = installColorScheme(true);

    // Subscribe first, the way the app shell does, then pick a palette.
    // setTheme alone never attaches a listener, so this is what proves detach.
    initializeTheme();
    expect(media.listenerCount()).toBe(1);
    setTheme("glass");
    expect(media.listenerCount()).toBe(0);

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("glass");
    expect(document.documentElement.classList.contains("theme-glass")).toBe(true);

    media.setDark(false);

    expect(document.documentElement.classList.contains("theme-glass")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("glass");
  });

  it("stores an explicit system choice without freezing the resolved palette", () => {
    const media = installColorScheme(true);

    setTheme("system");

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(false);

    media.setDark(false);

    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
  });

  it("paints Nocturne as one dark surface without a light variant", () => {
    installColorScheme(false);

    setTheme("nocturne");

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("nocturne");
    expect(
      document.documentElement.classList.contains("theme-nocturne"),
    ).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(
      false,
    );
  });

  it("reloads a stored system preference without rewriting the resolved palette", () => {
    const media = installColorScheme(false);
    localStorage.setItem(THEME_STORAGE_KEY, "system");

    expect(initializeTheme()).toBe("snow");
    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");

    media.setDark(true);

    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
  });
});

describe("theme script before hydration", () => {
  it("paints the OS theme without writing the fallback into localStorage", () => {
    installColorScheme(true);

    runThemeScript();

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(false);
  });

  it("paints a stored system preference from the OS without overwriting it", () => {
    installColorScheme(false);
    localStorage.setItem(THEME_STORAGE_KEY, "system");

    runThemeScript();

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("still paints an explicit stored theme", () => {
    installColorScheme(true);
    localStorage.setItem(THEME_STORAGE_KEY, "glass");

    runThemeScript();

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("glass");
    expect(document.documentElement.classList.contains("theme-glass")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("paints a stored Nocturne preference before hydration", () => {
    installColorScheme(false);
    localStorage.setItem(THEME_STORAGE_KEY, "nocturne");

    runThemeScript();

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("nocturne");
    expect(
      document.documentElement.classList.contains("theme-nocturne"),
    ).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(
      false,
    );
  });

  it.each([
    ["Mozilla/5.0 (Windows NT 10.0) OpenDeepTutor/1.7.4 (Windows; x64)", "windows"],
    ["Mozilla/5.0 OpenDeepTutor/1.7.0 (Windows)", "windows"],
    ["Mozilla/5.0 (Windows NT 10.0) Chrome/131.0.0.0", undefined],
    ["Mozilla/5.0 OpenDeepTutor/1.7.4 (macOS; arm64)", undefined],
  ])("sets the desktop frame for the matching user agent: %s", (ua, frame) => {
    installColorScheme(false);
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);

    runThemeScript();

    expect(document.documentElement.dataset.desktopFrame).toBe(frame);
  });

  it("sets the Windows frame even when localStorage is unavailable", () => {
    installColorScheme(false);
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 OpenDeepTutor/1.7.4 (Windows; x64)",
    );
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("SecurityError");
    });

    runThemeScript();

    expect(document.documentElement.dataset.desktopFrame).toBe("windows");
  });
});

describe("desktop theme event", () => {
  const dispatchTheme = (theme: unknown) =>
    window.dispatchEvent(new CustomEvent("deeptutor:theme", { detail: { theme } }));

  it("applies an explicit theme pushed from the desktop shell without a reload", () => {
    installColorScheme(false);
    initializeTheme();
    const seen: string[] = [];
    const unsubscribe = subscribeToThemeChanges((theme) => seen.push(theme));

    dispatchTheme("glass");

    expect(document.documentElement.classList.contains("theme-glass")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("glass");
    expect(seen).toContain("glass");
    unsubscribe();
  });

  it("follows the OS when the shell reports the system preference", () => {
    const media = installColorScheme(true);
    initializeTheme();

    dispatchTheme("system");

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.documentElement.classList.contains("dark")).toBe(true);

    media.setDark(false);

    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("ignores unknown values instead of storing them", () => {
    installColorScheme(false);
    initializeTheme();

    dispatchTheme("neon");
    dispatchTheme(undefined);

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(document.documentElement.classList.contains("theme-glass")).toBe(false);
    expect(document.documentElement.classList.contains("theme-snow")).toBe(true);
  });
});

describe("appearance settings", () => {
  it("offers a System option alongside the explicit themes", () => {
    const source = readFileSync(
      path.join(process.cwd(), "features", "settings", "sections", "AppearanceSettingsSection.tsx"),
      "utf8",
    );

    expect(source).toMatch(/id:\s*"system"/);
    expect(source).toMatch(/t\("System"\)/);
  });

  it("starts the live system listener from the app shell", () => {
    const source = readFileSync(path.join(process.cwd(), "context", "AppShellContext.tsx"), "utf8");

    expect(source).toMatch(/initializeTheme\s*\(/);
  });
});
