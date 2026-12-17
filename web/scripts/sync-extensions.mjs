#!/usr/bin/env node

/**
 * Registers the page plugins in `web/extensions/*`.
 *
 * The host never imports a plugin by hand: this script reads each
 * `plugin.json`, validates it, and writes `extensions/.generated/registry.ts`
 * — the lazy route table, the nav declarations and the small pure selectors
 * the shell calls (see `extensions/nav.ts`). The generated file is committed
 * so a plugin change is visible in review, and so a production build needs
 * nothing but Node (`node:22-slim` in the Dockerfile's frontend stage).
 *
 * Run `node scripts/sync-extensions.mjs` after editing a manifest;
 * `--check` fails instead of writing, which is what CI runs.
 */

import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { format } from "prettier";

const scriptDirectory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(scriptDirectory, "..");
const extensionsRoot = path.join(webRoot, "extensions");
const generatedRoot = path.join(extensionsRoot, ".generated");
const registryPath = path.join(generatedRoot, "registry.ts");
const check = process.argv.includes("--check");

const SCHEMA = "deeptutor.extension/v1";
const SHELVES = ["home", "learning", "resources", "partners", "personalization"];
const SLOTS = ["page-bar-meta", "page-bar-actions", "page-header"];
/** Gates the host resolves; keep in step with `extensions/gates.ts`. */
const GATES = ["always", "workspace-has-course"];
/** Icons a manifest may name, so a plugin never reaches into the icon package. */
const ICONS = {
  book: { export: "BookOpen", local: "BookIcon" },
  calendar: { export: "CalendarDays", local: "CalendarIcon" },
  chart: { export: "ChartNoAxesColumn", local: "ChartIcon" },
  clock: { export: "Clock", local: "ClockIcon" },
  flask: { export: "FlaskConical", local: "FlaskIcon" },
  graduation: { export: "GraduationCap", local: "GraduationIcon" },
  library: { export: "Library", local: "LibraryIcon" },
  map: { export: "Map", local: "MapIcon" },
  network: { export: "Network", local: "NetworkIcon" },
  sparkles: { export: "Sparkles", local: "SparklesIcon" },
  table: { export: "Table2", local: "TableIcon" },
};
const PAGE_EXTENSIONS = [".tsx", ".ts", ".jsx", ".js"];

const problems = [];
const fail = (where, message) => problems.push(`${where}: ${message}`);

function readJson(file) {
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch (error) {
    fail(path.relative(webRoot, file), `not valid JSON (${error.message})`);
    return null;
  }
}

function isKebab(value) {
  return typeof value === "string" && /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(value);
}

function readPluginDirectories() {
  if (!existsSync(extensionsRoot)) return [];
  return readdirSync(extensionsRoot)
    .filter((name) => !name.startsWith(".") && !name.startsWith("_"))
    .filter((name) => statSync(path.join(extensionsRoot, name)).isDirectory())
    .sort((left, right) => left.localeCompare(right))
    .filter((name) => existsSync(path.join(extensionsRoot, name, "plugin.json")));
}

/** Resolve a manifest's page reference to a real module in this plugin. */
function resolvePageModule(pluginId, pluginRoot, page, where) {
  if (typeof page !== "string" || !page.trim()) {
    fail(where, "page must be a module path");
    return null;
  }
  if (!page.startsWith("./")) {
    fail(where, `page "${page}" must be relative to the plugin directory (./…)`);
    return null;
  }
  const relative = page.slice(2);
  const absolute = path.resolve(pluginRoot, relative);
  if (!absolute.startsWith(`${pluginRoot}${path.sep}`) && absolute !== pluginRoot) {
    fail(where, `page "${page}" escapes the plugin directory`);
    return null;
  }
  const found = PAGE_EXTENSIONS.map((extension) => `${absolute}${extension}`).find((candidate) =>
    existsSync(candidate),
  );
  if (!found) {
    fail(where, `page "${page}" has no matching ${PAGE_EXTENSIONS.join("/")} file`);
    return null;
  }
  const withoutExtension = relative.replace(/\.(tsx?|jsx?)$/, "");
  return `@/extensions/${pluginId}/${withoutExtension}`;
}

function readManifest(pluginId, pluginRoot) {
  const manifestPath = path.join(pluginRoot, "plugin.json");
  const where = path.relative(webRoot, manifestPath);
  const manifest = readJson(manifestPath);
  if (!manifest) return null;

  if (manifest.$schema !== SCHEMA) {
    fail(where, `$schema must be "${SCHEMA}"`);
  }
  if (manifest.id !== pluginId) {
    fail(where, `id "${manifest.id}" must match its directory name "${pluginId}"`);
  }
  if (!isKebab(pluginId)) {
    fail(where, `plugin id "${pluginId}" must be kebab-case`);
  }
  if (typeof manifest.name !== "string" || !manifest.name.trim()) {
    fail(where, "name is required");
  }

  const defaultGate = manifest.gate ?? "always";
  if (!GATES.includes(defaultGate)) {
    fail(where, `gate "${defaultGate}" is not one the host resolves (${GATES.join(", ")})`);
  }

  const routes = Array.isArray(manifest.routes) ? manifest.routes : [];
  if (routes.length === 0) fail(where, "at least one route is required");
  const seenPaths = new Set();
  const routeEntries = [];
  for (const [index, route] of routes.entries()) {
    const routeWhere = `${where} routes[${index}]`;
    const routePath = route.path;
    if (typeof routePath !== "string" || !routePath.startsWith(`/ext/${pluginId}`)) {
      fail(routeWhere, `path "${routePath}" must start with /ext/${pluginId}`);
      continue;
    }
    if (routePath.endsWith("/") && routePath !== "/") {
      fail(routeWhere, `path "${routePath}" must not end with a slash`);
      continue;
    }
    if (seenPaths.has(routePath)) {
      fail(routeWhere, `path "${routePath}" is declared twice`);
      continue;
    }
    seenPaths.add(routePath);
    const gate = route.gate ?? defaultGate;
    if (!GATES.includes(gate)) {
      fail(routeWhere, `gate "${gate}" is not one the host resolves`);
      continue;
    }
    const modulePath = resolvePageModule(pluginId, pluginRoot, route.page, routeWhere);
    if (!modulePath) continue;
    const segments = routePath.split("/").filter(Boolean);
    for (const segment of segments) {
      const param = /^\[([A-Za-z_][A-Za-z0-9_]*)\]$/.exec(segment);
      if (segment.startsWith("[") && !param) {
        fail(routeWhere, `dynamic segment "${segment}" must read as [name]`);
      }
    }
    routeEntries.push({ path: routePath, segments, gate, modulePath });
  }

  const nav = Array.isArray(manifest.nav) ? manifest.nav : [];
  const seenIds = new Set();
  const topNavIds = new Set();
  const parsedNav = [];
  for (const [index, entry] of nav.entries()) {
    const entryWhere = `${where} nav[${index}]`;
    if (!isKebab(entry.id)) {
      fail(entryWhere, `id "${entry.id}" must be kebab-case`);
      continue;
    }
    if (seenIds.has(entry.id)) {
      fail(entryWhere, `id "${entry.id}" is declared twice`);
      continue;
    }
    seenIds.add(entry.id);
    if (!seenPaths.has(entry.path)) {
      fail(entryWhere, `path "${entry.path}" is not one of this plugin's routes`);
      continue;
    }
    if (typeof entry.label !== "string" || !entry.label.trim()) {
      fail(entryWhere, "label is required (an i18n key)");
      continue;
    }
    const icon = ICONS[entry.icon];
    if (!icon) {
      fail(entryWhere, `icon "${entry.icon}" is not in the host allow-list (${Object.keys(ICONS).join(", ")})`);
      continue;
    }
    const gate = entry.gate ?? defaultGate;
    if (!GATES.includes(gate)) {
      fail(entryWhere, `gate "${gate}" is not one the host resolves`);
      continue;
    }
    if (
      entry.section !== undefined &&
      (typeof entry.section !== "string" || !isKebab(entry.section))
    ) {
      fail(entryWhere, `section "${entry.section}" must be a kebab-case shelf id`);
      continue;
    }
    let topNav;
    if (entry.topNav !== undefined) {
      if (
        !entry.topNav ||
        typeof entry.topNav !== "object" ||
        Array.isArray(entry.topNav) ||
        typeof entry.topNav.after !== "string" ||
        !entry.topNav.after
      ) {
        fail(entryWhere, "topNav.after must name the shelf this entry follows");
        continue;
      }
      if (!entry.section) {
        fail(entryWhere, "topNav requires section to name its shelf id");
        continue;
      }
      if (SHELVES.includes(entry.section)) {
        fail(entryWhere, `topNav section "${entry.section}" is already a core shelf`);
        continue;
      }
      if (topNavIds.has(entry.section)) {
        fail(entryWhere, `topNav section "${entry.section}" is declared twice`);
        continue;
      }
      topNavIds.add(entry.section);
      topNav = { after: entry.topNav.after };
    }
    const surfaces = Array.isArray(entry.surfaces) ? entry.surfaces : undefined;
    if (surfaces?.some((surface) => typeof surface !== "string" || !surface)) {
      fail(entryWhere, "surfaces must be non-empty strings");
      continue;
    }
    const policyPath = entry.policyPath;
    if (policyPath !== undefined && !seenPaths.has(policyPath) && !nav.some((row) => row.path === policyPath)) {
      fail(entryWhere, `policyPath "${policyPath}" is not one of this plugin's routes`);
      continue;
    }
    parsedNav.push({ entry, entryWhere, icon, gate, surfaces, policyPath, topNav });
  }

  const navEntries = [];
  const topNavEntries = [];
  const knownShelves = new Set([...SHELVES, ...topNavIds]);
  for (const { entry, entryWhere, icon, gate, surfaces, policyPath, topNav } of parsedNav) {
    const section = entry.section;
    if (section !== undefined && !knownShelves.has(section)) {
      fail(entryWhere, `section "${section}" is not a sidebar shelf`);
      continue;
    }
    const shelves = Array.isArray(entry.shelves) ? entry.shelves : [];
    const unknownShelf = shelves.find((shelf) => !knownShelves.has(shelf));
    if (unknownShelf) {
      fail(entryWhere, `shelf "${unknownShelf}" is not a sidebar shelf`);
      continue;
    }
    if (topNav) {
      if (!knownShelves.has(topNav.after) || topNav.after === section) {
        fail(entryWhere, `topNav.after "${topNav.after}" is not another sidebar shelf`);
        continue;
      }
      topNavEntries.push({
        id: section,
        href: entry.path,
        label: entry.label,
        icon,
        gate,
        surfaces,
        after: topNav.after,
      });
    }
    navEntries.push({
      id: entry.id,
      href: entry.path,
      label: entry.label,
      icon,
      gate,
      tooltipKey: typeof entry.tooltip === "string" && entry.tooltip ? entry.tooltip : undefined,
      surfaces,
      sidebar: entry.sidebar === true,
      page: entry.page === true,
      section,
      shelves,
      palette: entry.palette === true,
      policyPath,
    });
  }

  const slots = Array.isArray(manifest.slots) ? manifest.slots : [];
  for (const [index, slot] of slots.entries()) {
    const slotWhere = `${where} slots[${index}]`;
    if (!SLOTS.includes(slot.slot)) {
      fail(slotWhere, `slot "${slot.slot}" is not one the host renders (${SLOTS.join(", ")})`);
    }
    if (!seenPaths.has(slot.page)) {
      fail(slotWhere, `page "${slot.page}" is not one of this plugin's routes`);
    }
  }

  return { id: pluginId, routes: routeEntries, nav: navEntries, topNav: topNavEntries };
}

function quote(value) {
  return JSON.stringify(value);
}

function renderSurfaces(surfaces) {
  return `[${surfaces.map(quote).join(", ")}]`;
}

async function renderRegistry(plugins) {
  const routes = plugins.flatMap((plugin) => plugin.routes);
  const nav = plugins.flatMap((plugin) => plugin.nav);
  const topNav = plugins.flatMap((plugin) => plugin.topNav);
  const icons = [...nav, ...topNav]
    .map((entry) => entry.icon)
    .filter((icon, index, all) => all.findIndex((other) => other.export === icon.export) === index)
    .sort((left, right) => left.export.localeCompare(right.export));

  const lines = [];
  lines.push("// AUTO-GENERATED by scripts/sync-extensions.mjs — do not edit.");
  lines.push("// Source: web/extensions/*/plugin.json");
  lines.push("// Regenerate with `npm run sync:extensions`.");
  lines.push("");
  const usedIconSpecifiers = icons.map((icon) =>
    icon.export === icon.local ? icon.export : `${icon.export} as ${icon.local}`,
  );
  if (usedIconSpecifiers.length > 0) {
    lines.push(`import { ${usedIconSpecifiers.join(", ")} } from "lucide-react";`);
    lines.push("");
  }
  lines.push('import { matchExtensionRoutes } from "@/extensions/matcher";');
  lines.push("import {");
  lines.push("  categoryOfExtensionPath,");
  lines.push("  extensionPathAvailable,");
  lines.push("  selectNavEntries,");
  lines.push("  selectPageEntries,");
  lines.push("  selectPaletteEntries,");
  lines.push("  selectShelfEntries,");
  lines.push("  selectTopNavEntries,");
  lines.push('} from "@/extensions/nav";');
  lines.push("import type {");
  lines.push("  ExtensionGateState,");
  lines.push("  ExtensionNavEntry,");
  lines.push("  ExtensionRoute,");
  lines.push("  ExtensionShelf,");
  lines.push("  ExtensionTopNavEntry,");
  lines.push('} from "@/extensions/types";');
  lines.push("");

  lines.push("/** Every declared plugin page, in manifest order. */");
  lines.push("export const EXTENSION_ROUTES: readonly ExtensionRoute[] = [");
  for (const route of routes) {
    lines.push("  {");
    lines.push(`    path: ${quote(route.path)},`);
    lines.push(`    segments: [${route.segments.map(quote).join(", ")}],`);
    lines.push(`    gate: ${quote(route.gate)},`);
    lines.push(`    load: () => import(${quote(route.modulePath)}),`);
    lines.push("  },");
  }
  lines.push("];");
  lines.push("");

  lines.push("/** Every declared nav entry, in manifest order. */");
  lines.push("export const EXTENSION_NAV: readonly ExtensionNavEntry[] = [");
  for (const entry of nav) {
    lines.push("  {");
    lines.push(`    id: ${quote(entry.id)},`);
    lines.push(`    href: ${quote(entry.href)},`);
    lines.push(`    label: ${quote(entry.label)},`);
    lines.push(`    icon: ${entry.icon.local},`);
    lines.push(`    gate: ${quote(entry.gate)},`);
    if (entry.tooltipKey) lines.push(`    tooltipKey: ${quote(entry.tooltipKey)},`);
    if (entry.surfaces) lines.push(`    surfaces: ${renderSurfaces(entry.surfaces)},`);
    lines.push(`    sidebar: ${entry.sidebar},`);
    lines.push(`    page: ${entry.page},`);
    if (entry.section) lines.push(`    section: ${quote(entry.section)},`);
    lines.push(`    shelves: ${renderSurfaces(entry.shelves)},`);
    lines.push(`    palette: ${entry.palette},`);
    if (entry.policyPath) lines.push(`    policyPath: ${quote(entry.policyPath)},`);
    lines.push("  },");
  }
  lines.push("];");
  lines.push("");

  lines.push("/** Plugin shelves promoted to top-level sidebar entries, in declaration order. */");
  lines.push("export const EXTENSION_TOP_NAV: readonly ExtensionTopNavEntry[] = [");
  for (const entry of topNav) {
    lines.push("  {");
    lines.push(`    id: ${quote(entry.id)},`);
    lines.push(`    href: ${quote(entry.href)},`);
    lines.push(`    label: ${quote(entry.label)},`);
    lines.push(`    icon: ${entry.icon.local},`);
    lines.push(`    gate: ${quote(entry.gate)},`);
    if (entry.surfaces) lines.push(`    surfaces: ${renderSurfaces(entry.surfaces)},`);
    lines.push(`    after: ${quote(entry.after)},`);
    lines.push("  },");
  }
  lines.push("];");
  lines.push("");

  lines.push("/**");
  lines.push(" * The shipped arrangement: every gate the host resolves, assumed open.");
  lines.push(" * Module-level constants use it so the server and the client agree on");
  lines.push(" * which slots exist before any workspace answers; whether a slot is");
  lines.push(" * offered here is decided at render time by `useExtensionGates()`.");
  lines.push(" */");
  lines.push("export const EXTENSION_STATIC_GATES: ExtensionGateState = {");
  for (const gate of GATES) lines.push(`  ${quote(gate)}: true,`);
  lines.push("};");
  lines.push("");
  lines.push("/** The plugin page this pathname opens, or null. */");
  lines.push("export function matchExtensionRoute(pathname: string) {");
  lines.push("  return matchExtensionRoutes(EXTENSION_ROUTES, pathname);");
  lines.push("}");
  lines.push("");
  lines.push("/** Plugin rows for the primary sidebar. */");
  lines.push("export function extensionNavEntries(gates: ExtensionGateState): ExtensionNavEntry[] {");
  lines.push("  return selectNavEntries(EXTENSION_NAV, gates);");
  lines.push("}");
  lines.push("");
  lines.push("/** Plugin shelves promoted to top-level sidebar entries. */");
  lines.push(
    "export function extensionTopNavEntries(gates: ExtensionGateState): ExtensionTopNavEntry[] {",
  );
  lines.push("  return selectTopNavEntries(EXTENSION_TOP_NAV, gates);");
  lines.push("}");
  lines.push("");
  lines.push("/** Plugin pages of the sidebar's shelf tree. */");
  lines.push("export function extensionPageEntries(gates: ExtensionGateState) {");
  lines.push("  return selectPageEntries(EXTENSION_NAV, gates);");
  lines.push("}");
  lines.push("");
  lines.push("/** Plugin overview rows for one shelf body. */");
  lines.push(
    "export function extensionShelfEntries(gates: ExtensionGateState, shelf: ExtensionShelf) {",
  );
  lines.push("  return selectShelfEntries(EXTENSION_NAV, gates, shelf);");
  lines.push("}");
  lines.push("");
  lines.push("/** Plugin shortcuts for ⌘K. */");
  lines.push("export function extensionPaletteShortcuts(gates: ExtensionGateState): ExtensionNavEntry[] {");
  lines.push("  return selectPaletteEntries(EXTENSION_NAV, gates);");
  lines.push("}");
  lines.push("");
  lines.push("/** Whether the plugin owning this path is available in this workspace. */");
  lines.push("export function extensionAvailable(pathname: string, gates: ExtensionGateState): boolean {");
  lines.push("  return extensionPathAvailable(EXTENSION_NAV, pathname, gates);");
  lines.push("}");
  lines.push("");
  lines.push("/** The shelf a plugin page belongs to, or null for the host's own pages. */");
  lines.push("export function extensionCategoryFor(pathname: string): ExtensionShelf | null {");
  lines.push("  return categoryOfExtensionPath(EXTENSION_NAV, pathname);");
  lines.push("}");
  lines.push("");

  return format(`${lines.join("\n")}`, { parser: "typescript" });
}

async function main() {
  const plugins = [];
  for (const pluginId of readPluginDirectories()) {
    const manifest = readManifest(pluginId, path.join(extensionsRoot, pluginId));
    if (manifest) plugins.push(manifest);
  }

  if (problems.length > 0) {
    console.error("[extensions] Manifest validation failed:");
    for (const problem of problems) console.error(`- ${problem}`);
    process.exit(1);
  }

  const contents = await renderRegistry(plugins);
  const current = existsSync(registryPath) ? readFileSync(registryPath, "utf8") : "";

  if (check) {
    if (current !== contents) {
      console.error(
        "[extensions] extensions/.generated/registry.ts is out of date. " +
          "Run `npm run sync:extensions` and commit the result.",
      );
      process.exit(1);
    }
    console.log(`[extensions] ${plugins.length} plugin(s) registered, registry up to date.`);
    return;
  }

  if (current === contents) {
    console.log(`[extensions] ${plugins.length} plugin(s) registered, registry unchanged.`);
    return;
  }
  mkdirSync(generatedRoot, { recursive: true });
  writeFileSync(registryPath, contents, "utf8");
  console.log(
    `[extensions] ${plugins.length} plugin(s) registered, wrote ${path.relative(webRoot, registryPath)}.`,
  );
}

await main();
