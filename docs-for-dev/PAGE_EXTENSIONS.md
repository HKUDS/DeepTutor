# Page plugins

[Handbook](README.md) · [Plugins (Python extensions)](PLUGINS.md) · [Course Map](COURSE_MAP.md)

A page plugin is a feature that owns its pages, components and API client while
the host keeps the shell: sidebar, page bar, ⌘K, layout. It is the frontend half
only; a feature's routers and services stay where they are, and the plugin calls
them through its own `api.ts`.

The Course Map (`web/extensions/course-map/`) is the reference plugin.

## Directory layout

```
web/extensions/<id>/
  plugin.json       # manifest: schema deeptutor.extension/v1
  api.ts            # its own HTTP client
  availability.ts   # per-workspace questions its gate answers
  components/       # its components
  pages/            # one module per route; the default export is the page
```

## Manifest

```json
{
  "$schema": "deeptutor.extension/v1",
  "id": "course-map",
  "name": "Course Map",
  "gate": "workspace-has-course",
  "routes": [
    { "path": "/ext/course-map", "page": "./pages/CourseMapRoute" },
    { "path": "/ext/course-map/lectures/[n]", "page": "./pages/LectureRoute" }
  ],
  "nav": [
    {
      "id": "course-map",
      "path": "/ext/course-map",
      "label": "Course Map",
      "icon": "map",
      "surfaces": ["reading"],
      "sidebar": true,
      "page": true,
      "section": "course-map",
      "topNav": { "after": "resources" },
      "palette": true
    },
    {
      "id": "course-map-concepts",
      "path": "/ext/course-map/concepts",
      "label": "Concept Graph",
      "icon": "network",
      "surfaces": ["reading"],
      "section": "course-map",
      "palette": true,
      "policyPath": "/ext/course-map"
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `$schema` | Must be `deeptutor.extension/v1` |
| `id` | Kebab-case, equal to the directory name |
| `gate` | Default gate for every route and nav entry of the plugin |
| `routes[].path` | Absolute path under `/ext/<id>`; dynamic segments read `[name]` |
| `routes[].page` | `./`-relative module; its default export takes `{ params }` |
| `nav[].label`, `nav[].tooltip` | i18n keys, resolved from `web/locales/<lang>/app.json` |
| `nav[].icon` | A name from the host allow-list: `book`, `calendar`, `chart`, `clock`, `flask`, `graduation`, `library`, `map`, `network`, `sparkles`, `table` |
| `nav[].surfaces` | Learning-account surfaces allowed to see it (see `nav-entries.ts`) |
| `nav[].sidebar` | A row in the primary sidebar |
| `nav[].page` | A page of its shelf: the sidebar tree and the page bar |
| `nav[].section` | The shelf that owns the page (`home`, `learning`, … or a shelf this plugin declares with `topNav`) |
| `nav[].shelves` | Shelf bodies that also show it as an overview row |
| `nav[].palette` | A ⌘K shortcut; `nav[].policyPath` picks the entry whose surfaces gate it |
| `nav[].topNav` | Promotes the entry to a top-level sidebar shelf, placed after the `after` shelf (`resources`, …); requires `section` to name the new shelf |

Gates the host resolves: `always` and `workspace-has-course` (the Space has an
imported course map). A gate name the host cannot resolve reads as closed, so
the page is hidden rather than shown broken. Adding a gate is a host change:
declare it in `web/extensions/gates.ts`, then add it to `GATES` in
`web/scripts/sync-extensions.mjs`, which validates manifests.

## Generated registry

```bash
npm run sync:extensions     # rewrite web/extensions/.generated/registry.ts
npm run extensions:check    # fail instead of writing (runs in check:fast)
```

The generator reads every `web/extensions/*/plugin.json`, rejects an invalid
manifest (schema, id, paths, gate, icon, page module, nav ids, slots) and writes
`web/extensions/.generated/registry.ts`. That file is committed so a plugin
change is visible in review, and it is plain TypeScript, so a production build
needs nothing but Node. CI's `check:fast` runs `extensions:check`, so a manifest
edit that was not regenerated fails the gate.

The registry is the only thing the shell imports:

| Export | Used by |
| --- | --- |
| `EXTENSION_ROUTES`, `matchExtensionRoute` | `app/(workspace)/ext/[...slug]/page.tsx` |
| `EXTENSION_NAV`, `extensionNavEntries` | `components/sidebar/nav-entries.ts` (primary sidebar) |
| `extensionTopNavEntries` | `CategoryNavigation` and `page-sections.ts` (top-level plugin shelves) |
| `extensionPageEntries` | `components/sidebar/page-sections.ts` (shelf tree, page bar) |
| `extensionShelfEntries` | `CategoryNavigation` and `LearningNavigation` (shelf bodies) |
| `extensionPaletteShortcuts` | `CommandPalette` (⌘K) |
| `extensionAvailable` | `SidebarNav` (a gate closed hides the row) |
| `extensionCategoryFor` | `lib/navigation.ts` (which shelf lights up) |
| `EXTENSION_STATIC_GATES` | module-level constants that must match between server and tests |

Render-time gates come from `useExtensionGates()` in `web/extensions/gates.ts`;
`EXTENSION_STATIC_GATES` is the shipped arrangement (every gate open) that
module-level constants use before a workspace has answered.

## Routing

Every declared page opens through the single catch-all route
`app/(workspace)/ext/[...slug]/page.tsx`. It matches the URL against
`EXTENSION_ROUTES` — a static path first, then `[param]` segments, most
specific first — calls `notFound()` when nothing matches, and lazy-loads the
matched page with the extracted parameters (`…/lectures/[n]` → `{ n }`).

Plugins live under `/ext/<id>` so plugin URLs never occupy the host's namespace.
`/course*` predates the Course Map plugin and redirects to `/ext/course-map*`
in `web/next.config.js`.

## Adding a page

1. Create `web/extensions/<id>/` with `plugin.json` and its `pages/` modules.
2. Run `npm run sync:extensions` and commit the regenerated registry.
3. Add the plugin's strings to every locale under `web/locales/` — the
   `i18n:check` gate (`i18n:parity` + `i18n:audit`) reads the `t()` keys of
   `extensions/` like any other source.
4. `npm run check:fast` and `npm run build`; the catch-all route and the
   plugin's chunks appear in the build output.
