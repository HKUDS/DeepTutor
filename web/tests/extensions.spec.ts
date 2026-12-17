import { describe, expect, it } from "vitest";

import {
  EXTENSION_NAV,
  EXTENSION_ROUTES,
  EXTENSION_TOP_NAV,
  extensionAvailable,
  extensionCategoryFor,
  extensionNavEntries,
  extensionPageEntries,
  extensionPaletteShortcuts,
  extensionShelfEntries,
  extensionTopNavEntries,
  matchExtensionRoute,
} from "@/extensions/.generated/registry";
import { matchExtensionRoutes, normalizeExtensionPath } from "@/extensions/matcher";
import {
  categoryOfExtensionPath,
  extensionPathAvailable,
  selectNavEntries,
  selectPageEntries,
  selectPaletteEntries,
  selectShelfEntries,
  selectTopNavEntries,
} from "@/extensions/nav";
import type {
  ExtensionGateState,
  ExtensionNavEntry,
  ExtensionRoute,
} from "@/extensions/types";

const route = (path: string, segments: string[]): ExtensionRoute => ({
  path,
  segments,
  gate: "always",
  load: async () => ({ default: () => null }),
});

const navEntry = (overrides: Partial<ExtensionNavEntry>): ExtensionNavEntry => ({
  id: "page",
  href: "/ext/demo",
  label: "Demo",
  icon: (() => null) as unknown as ExtensionNavEntry["icon"],
  gate: "always",
  sidebar: false,
  page: false,
  shelves: [],
  palette: false,
  ...overrides,
});

const gates = (...open: string[]): ExtensionGateState =>
  Object.fromEntries([...open, "always"].map((gate) => [gate, true]));

describe("extension route matching", () => {
  it("matches a static path exactly", () => {
    const match = matchExtensionRoutes([route("/ext/demo", ["ext", "demo"])], "/ext/demo");
    expect(match?.route.path).toBe("/ext/demo");
    expect(match?.params).toEqual({});
  });

  it("ignores a trailing slash, a query and a hash", () => {
    const routes = [route("/ext/demo", ["ext", "demo"])];
    expect(matchExtensionRoutes(routes, "/ext/demo/")?.route.path).toBe("/ext/demo");
    expect(normalizeExtensionPath("/ext/demo?x=1")).toBe("/ext/demo");
    expect(normalizeExtensionPath("/ext/demo#anchor")).toBe("/ext/demo");
  });

  it("extracts [param] segments", () => {
    const routes = [route("/ext/demo/lectures/[n]", ["ext", "demo", "lectures", "[n]"])];
    const match = matchExtensionRoutes(routes, "/ext/demo/lectures/9");
    expect(match?.params).toEqual({ n: "9" });
  });

  it("prefers a static path over a dynamic one and the most specific dynamic one", () => {
    const routes = [
      route("/ext/demo/[a]", ["ext", "demo", "[a]"]),
      route("/ext/demo/latest", ["ext", "demo", "latest"]),
      route("/ext/demo/[a]/[b]", ["ext", "demo", "[a]", "[b]"]),
      route("/ext/demo/[a]/edit", ["ext", "demo", "[a]", "edit"]),
    ];
    expect(matchExtensionRoutes(routes, "/ext/demo/latest")?.route.path).toBe("/ext/demo/latest");
    expect(matchExtensionRoutes(routes, "/ext/demo/1/edit")?.route.path).toBe(
      "/ext/demo/[a]/edit"
    );
    expect(matchExtensionRoutes(routes, "/ext/demo/1/2")?.route.path).toBe("/ext/demo/[a]/[b]");
  });

  it("returns null for an undeclared path and for a wrong segment count", () => {
    const routes = [route("/ext/demo/lectures/[n]", ["ext", "demo", "lectures", "[n]"])];
    expect(matchExtensionRoutes(routes, "/ext/demo")).toBeNull();
    expect(matchExtensionRoutes(routes, "/ext/demo/lectures")).toBeNull();
    expect(matchExtensionRoutes(routes, "/ext/demo/lectures/9/extra")).toBeNull();
  });

  it("resolves the registered Course Map pages", () => {
    expect(matchExtensionRoute("/ext/course-map")?.route.path).toBe("/ext/course-map");
    expect(matchExtensionRoute("/ext/course-map/concepts")?.route.path).toBe(
      "/ext/course-map/concepts"
    );
    const lecture = matchExtensionRoute("/ext/course-map/lectures/12");
    expect(lecture?.route.path).toBe("/ext/course-map/lectures/[n]");
    expect(lecture?.params).toEqual({ n: "12" });
    // The pre-plugin URLs are redirects in next.config.js, not pages.
    expect(matchExtensionRoute("/course")).toBeNull();
  });
});

describe("extension registry", () => {
  it("declares a route for every nav entry and keeps plugin paths under /ext", () => {
    const paths = new Set(EXTENSION_ROUTES.map((entry) => entry.path));
    for (const entry of EXTENSION_NAV) expect(paths.has(entry.href)).toBe(true);
    for (const entry of EXTENSION_ROUTES) expect(entry.path.startsWith("/ext/")).toBe(true);
  });

  it("lists the Course Map as a top-level shelf, its shelf tree and ⌘K", () => {
    const open = gates("workspace-has-course");
    expect(extensionNavEntries(open).map((entry) => entry.href)).toEqual(["/ext/course-map"]);
    expect(extensionPageEntries(open).map((entry) => entry.href)).toEqual(["/ext/course-map"]);
    expect(extensionTopNavEntries(open)).toEqual([
      expect.objectContaining({
        id: "course-map",
        href: "/ext/course-map",
        label: "Course Map",
        surfaces: ["reading"],
        after: "resources",
      }),
    ]);
    // The top-level entry replaces the old Home/Learning sub-rows.
    expect(extensionShelfEntries(open, "home")).toEqual([]);
    expect(extensionShelfEntries(open, "learning")).toEqual([]);
    expect(extensionPaletteShortcuts(open).map((entry) => entry.href)).toEqual([
      "/ext/course-map",
      "/ext/course-map/concepts",
    ]);
  });

  it("hides every part of the plugin when its gate is closed", () => {
    const closed: ExtensionGateState = { always: true, "workspace-has-course": false };
    expect(extensionNavEntries(closed)).toEqual([]);
    expect(extensionTopNavEntries(closed)).toEqual([]);
    expect(extensionPageEntries(closed)).toEqual([]);
    expect(extensionShelfEntries(closed, "home")).toEqual([]);
    expect(extensionPaletteShortcuts(closed)).toEqual([]);
    expect(extensionAvailable("/ext/course-map", closed)).toBe(false);
    expect(extensionAvailable("/ext/course-map/lectures/3", closed)).toBe(false);
    // Paths no plugin claims are the host's own.
    expect(extensionAvailable("/chat", closed)).toBe(true);
    // A gate the host cannot resolve reads as closed, never as open.
    expect(extensionAvailable("/ext/course-map", { always: true })).toBe(false);
  });

  it("places plugin pages in the shelf their manifest names", () => {
    expect(extensionCategoryFor("/ext/course-map")).toBe("course-map");
    expect(extensionCategoryFor("/ext/course-map/lectures/9")).toBe("course-map");
    expect(extensionCategoryFor("/ext/course-map/concepts")).toBe("course-map");
    expect(extensionCategoryFor("/chat")).toBeNull();
    expect(EXTENSION_TOP_NAV.map((entry) => entry.id)).toEqual(["course-map"]);
  });
});

describe("extension nav selectors", () => {
  const entries = [
    navEntry({ id: "row", sidebar: true, page: true, section: "home", shelves: ["learning"], palette: true, gate: "gated" }),
    navEntry({ id: "other", href: "/ext/other", sidebar: true, palette: true }),
  ];

  it("filters each slot by its own flags and gate", () => {
    expect(selectNavEntries(entries, gates()).map((entry) => entry.id)).toEqual(["other"]);
    expect(selectPageEntries(entries, gates()).map((entry) => entry.id)).toEqual([]);
    expect(selectShelfEntries(entries, gates(), "learning").map((entry) => entry.id)).toEqual([]);
    expect(selectPaletteEntries(entries, gates()).map((entry) => entry.id)).toEqual(["other"]);
  });

  it("opens the gated entry once its gate opens", () => {
    const open = gates("gated");
    const topNav = [
      {
        id: "demo",
        href: "/ext/demo",
        label: "Demo",
        icon: (() => null) as unknown as ExtensionNavEntry["icon"],
        gate: "gated",
        after: "resources",
      },
    ];
    expect(selectTopNavEntries(topNav, gates())).toEqual([]);
    expect(selectTopNavEntries(topNav, open).map((entry) => entry.id)).toEqual(["demo"]);
    expect(selectNavEntries(entries, open).map((entry) => entry.id)).toEqual(["row", "other"]);
    expect(selectPageEntries(entries, open).map((entry) => entry.section)).toEqual(["home"]);
    expect(selectShelfEntries(entries, open, "learning").map((entry) => entry.id)).toEqual(["row"]);
    expect(selectPaletteEntries(entries, open).map((entry) => entry.id)).toEqual(["row", "other"]);
  });

  it("reads availability from the longest matching entry", () => {
    const nested = [
      navEntry({ id: "root", href: "/ext/demo", gate: "root" }),
      navEntry({ id: "child", href: "/ext/demo/detail", gate: "child" }),
    ];
    expect(extensionPathAvailable(nested, "/ext/demo/detail/1", gates("root"))).toBe(false);
    expect(extensionPathAvailable(nested, "/ext/demo/detail/1", gates("child"))).toBe(true);
    expect(extensionPathAvailable(nested, "/ext/demo", gates())).toBe(false);
    expect(extensionPathAvailable(nested, "/ext/unclaimed", gates())).toBe(true);
    expect(categoryOfExtensionPath(nested, "/ext/demo/detail/1")).toBeNull();
  });
});
