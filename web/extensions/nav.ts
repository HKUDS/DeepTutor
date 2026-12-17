import type {
  ExtensionGateState,
  ExtensionNavEntry,
  ExtensionShelf,
  ExtensionTopNavEntry,
} from "./types";
import { normalizeExtensionPath } from "./matcher";

/**
 * The shell's reading of a plugin's nav declarations.
 *
 * Every renderer (primary sidebar, shelf, shelf page tree, ⌘K) asks these
 * functions rather than naming a plugin, so a page that disappears — a Space
 * without a course map, a disabled plugin — disappears everywhere at once.
 * The functions are pure: they take the resolved gate state as an argument so
 * a module-level nav constant stays stable on the server and in tests.
 */

export type ExtensionSectionEntry = ExtensionNavEntry & { section: ExtensionShelf };

function open(entry: Pick<ExtensionNavEntry, "gate">, gates: ExtensionGateState): boolean {
  return gates[entry.gate] === true;
}

/** Whether `pathname` is the entry's page or something under it. */
function ownsPath(href: string, pathname: string): boolean {
  const path = normalizeExtensionPath(pathname);
  const page = normalizeExtensionPath(href);
  return path === page || path.startsWith(`${page}/`);
}

/** Plugin shelves promoted to top-level sidebar entries, in declaration order. */
export function selectTopNavEntries(
  topNav: readonly ExtensionTopNavEntry[],
  gates: ExtensionGateState,
): ExtensionTopNavEntry[] {
  return topNav.filter((entry) => open(entry, gates));
}

/** Primary sidebar rows, in declaration order. */
export function selectNavEntries(
  nav: readonly ExtensionNavEntry[],
  gates: ExtensionGateState,
): ExtensionNavEntry[] {
  return nav.filter((entry) => entry.sidebar && open(entry, gates));
}

/** The shelf page tree: entries that are a page of a shelf. */
export function selectPageEntries(
  nav: readonly ExtensionNavEntry[],
  gates: ExtensionGateState,
): ExtensionSectionEntry[] {
  return nav.filter(
    (entry): entry is ExtensionSectionEntry =>
      entry.page && entry.section !== undefined && open(entry, gates),
  );
}

/** Overview rows for one shelf body. */
export function selectShelfEntries(
  nav: readonly ExtensionNavEntry[],
  gates: ExtensionGateState,
  shelf: ExtensionShelf,
): ExtensionNavEntry[] {
  return nav.filter((entry) => entry.shelves.includes(shelf) && open(entry, gates));
}

/** ⌘K shortcuts. */
export function selectPaletteEntries(
  nav: readonly ExtensionNavEntry[],
  gates: ExtensionGateState,
): ExtensionNavEntry[] {
  return nav.filter((entry) => entry.palette && open(entry, gates));
}

/**
 * Whether the plugin behind this path is available here. Paths no plugin
 * claims are the host's own and are always available; the caller keeps
 * applying its own gates (learning policy, module inventory) on top.
 */
export function extensionPathAvailable(
  nav: readonly ExtensionNavEntry[],
  pathname: string,
  gates: ExtensionGateState,
): boolean {
  let owner: ExtensionNavEntry | null = null;
  let ownerLength = -1;
  for (const entry of nav) {
    if (!ownsPath(entry.href, pathname)) continue;
    const length = normalizeExtensionPath(entry.href).length;
    if (length > ownerLength) {
      owner = entry;
      ownerLength = length;
    }
  }
  return owner === null || open(owner, gates);
}

/** The shelf a plugin page belongs to, by the longest declared prefix. */
export function categoryOfExtensionPath(
  nav: readonly ExtensionNavEntry[],
  pathname: string,
): ExtensionShelf | null {
  let section: ExtensionShelf | null = null;
  let ownerLength = -1;
  for (const entry of nav) {
    if (!entry.section) continue;
    if (!ownsPath(entry.href, pathname)) continue;
    const length = normalizeExtensionPath(entry.href).length;
    if (length > ownerLength) {
      section = entry.section;
      ownerLength = length;
    }
  }
  return section;
}
