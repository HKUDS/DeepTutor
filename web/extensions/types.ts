import type { ComponentType } from "react";
import type { LucideIcon } from "lucide-react";

/**
 * Page plugins: a feature that owns its components, its API client and its
 * routes while the host keeps the shell — sidebar, page bar, ⌘K, layout.
 *
 * A plugin lives in `web/extensions/<id>/` with a static `plugin.json`; the
 * host never imports it by hand. `scripts/sync-extensions.mjs` reads the
 * manifests and writes `.generated/registry.ts`, which is what the shell
 * consumes, so adding a page is a manifest plus a directory, not a diff
 * against the sidebar.
 *
 * Page plugins are the frontend half of an extension only. Their URLs sit
 * under `/ext/<plugin-id>/…`, which keeps plugin routes out of the core
 * namespace and lets one catch-all route (`app/(workspace)/ext/[...slug]`)
 * resolve every declared page.
 */

/** The manifest schema every `plugin.json` declares. */
export const EXTENSION_MANIFEST_SCHEMA = "deeptutor.extension/v1";

/** Core shelves the sidebar draws; a plugin can also declare its own (see `topNav`). */
export type CoreExtensionShelf =
  | "home"
  | "learning"
  | "resources"
  | "partners"
  | "personalization";

export type ExtensionShelf = CoreExtensionShelf | (string & {});

/** Page chrome a plugin may describe for the host to render. */
export type ExtensionSlotName =
  | "page-bar-meta"
  | "page-bar-actions"
  | "page-header";

/** Props every extension page receives from the host route. */
export interface ExtensionPageProps {
  /** Route parameters extracted from the URL, e.g. `{ n: "9" }`. */
  params: Readonly<Record<string, string>>;
}

/** Shape a page module exports: one default component taking route params. */
export interface ExtensionPageModule {
  default: ComponentType<ExtensionPageProps>;
}

/** One declared page, ready for the host's catch-all route. */
export interface ExtensionRoute {
  /** Canonical path, dynamic segments written as `[name]`. */
  path: string;
  /** The same path split into segments, for matching. */
  segments: readonly string[];
  /** Gate that decides whether the page may be shown in this workspace. */
  gate: string;
  load: () => Promise<ExtensionPageModule>;
}

/** How a plugin asks to appear in the shell's navigation. */
export interface ExtensionNavEntry {
  id: string;
  /** Page the entry opens. */
  href: string;
  /** i18n key of the label, resolved from `web/locales/*`. */
  label: string;
  icon: LucideIcon;
  /** Gate that decides whether the entry is offered at all. */
  gate: string;
  /** i18n key of the tooltip, when the entry wants one. */
  tooltipKey?: string;
  /** Learning-account surfaces that may see the entry (see `nav-entries`). */
  surfaces?: readonly string[];
  /** Offer it in the primary sidebar list. */
  sidebar: boolean;
  /** Offer it as a page of its shelf (the sidebar tree and the page bar). */
  page: boolean;
  /** The shelf that owns the page, for the shelf tree and the page category. */
  section?: ExtensionShelf;
  /** Shelves that also show the page as an overview row. */
  shelves: readonly ExtensionShelf[];
  /** Offer it in the ⌘K palette. */
  palette: boolean;
  /** Href whose learning-policy surfaces gate the palette entry. */
  policyPath?: string;
}

/** A plugin page promoted to a top-level sidebar shelf. */
export interface ExtensionTopNavEntry {
  /** Shelf id, also the `section` its pages declare. */
  id: string;
  href: string;
  label: string;
  icon: LucideIcon;
  gate: string;
  surfaces?: readonly string[];
  /** Shelf id this entry is placed directly after. */
  after: string;
}

/**
 * Resolved gate answers for one render. The host owns which gates exist
 * (`web/extensions/gates.ts`); a gate a plugin names but the host cannot
 * resolve reads as `false`, so a typo hides the page instead of leaking it.
 */
export type ExtensionGateState = Readonly<Record<string, boolean>>;

export interface ExtensionRouteMatch {
  route: ExtensionRoute;
  params: Record<string, string>;
}

/** One route of `plugin.json`. */
export interface ExtensionRouteManifest {
  /** Absolute path, `/ext/<plugin-id>/…`, dynamic segments as `[name]`. */
  path: string;
  /** Page module, relative to the plugin directory. */
  page: string;
  /** Overrides the plugin's default gate. */
  gate?: string;
}

/** One navigation declaration of `plugin.json`. */
export interface ExtensionNavManifest {
  id: string;
  path: string;
  /** i18n key; kept in `web/locales/<lang>/app.json` with every other string. */
  label: string;
  /** Icon name from the host's allow-list (`scripts/sync-extensions.mjs`). */
  icon: string;
  gate?: string;
  tooltip?: string;
  surfaces?: readonly string[];
  sidebar?: boolean;
  page?: boolean;
  section?: ExtensionShelf;
  shelves?: readonly ExtensionShelf[];
  palette?: boolean;
  policyPath?: string;
  /** Promote this entry to a top-level shelf placed after another shelf. */
  topNav?: { after: string };
}

/** One declared slot of `plugin.json`. */
export interface ExtensionSlotManifest {
  slot: ExtensionSlotName;
  /** Route whose page offers the slot. */
  page: string;
}

/** The static `plugin.json` of one page plugin. */
export interface ExtensionManifest {
  $schema: typeof EXTENSION_MANIFEST_SCHEMA;
  id: string;
  name: string;
  description?: string;
  version?: string;
  /** Gate every route and nav entry inherits unless it names its own. */
  gate?: string;
  routes: readonly ExtensionRouteManifest[];
  nav?: readonly ExtensionNavManifest[];
  slots?: readonly ExtensionSlotManifest[];
}
