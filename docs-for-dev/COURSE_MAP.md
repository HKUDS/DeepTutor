# Course Map

A Course Map is one imported course inside one content Space: its lectures,
the slide deck of each lecture, the required and optional readings, and the
learner's own progress through them. It reads like a syllabus that knows where
you stopped.

The page is `/ext/course-map`, the concept graph `/ext/course-map/concepts` and
each lecture `/ext/course-map/lectures/<n>`; `/course*` redirects there. The
frontend is the [`course-map` page plugin](PAGE_EXTENSIONS.md). It owns a
top-level sidebar shelf directly after Resources, and that entry appears only
in a Space that has a course map, so an ordinary Space keeps the sidebar it had. The outline and each lecture's content are **Markdown
files**, not JSX: the pages render `courses/md/` and keep only the chrome and
the learner's controls.

## Storage

All files live in the active Space's own data directory, so switching Spaces
switches courses:

```
<space>/workspace/courses/course_map.json       # imported, read-only afterwards
<space>/workspace/courses/course_progress.json  # the learner's state; the only file the API writes
<space>/workspace/courses/slides/L01.pdf        # copies of the source decks
<space>/workspace/courses/md/index.md           # the outline the page renders
<space>/workspace/courses/md/lectures/NN.md     # one file per lecture
<space>/workspace/courses/md/concepts.md        # the concept table
```

Slide PDFs are copied rather than referenced: the deployment serves them from
the Space's data directory (bind-mounted at `/app/data`), so the
``原始 PDF #page=N`` link works inside the container. `slides.path` and
`source_roots` in `course_map.json` are written in that container form, and the
`/pdf` route resolves a path only when it stays inside `source_roots`.

## Markdown export

`scripts/course_md_export.py` renders `course_map.json` into `courses/md/`.
That directory is the single source of the page content and is also meant to be
opened outside DeepTutor: links are relative files, frontmatter carries the
counters, and no step reads the app.

```bash
# one Space of a deployment (data root holds user/workspaces/<ws>/...)
python3 scripts/course_md_export.py --data-root data --space ws_2d0d...ad53

# every Space under the data root, or a Space's own runtime home
python3 scripts/course_md_export.py --data-root data --all
python3 scripts/course_md_export.py --home <space>/.deeptutor

# elsewhere — the Markdown root for one course, <out>/<slug> with --all
python3 scripts/course_md_export.py --space ws_... --out /tmp/cs224n
```

What the files contain:

* `index.md` — frontmatter (`title`, `subtitle`, `slug`, `semester`,
  `course_url`, `lectures`, `slide_pages`, `readings`, `concepts`, `modules`),
  a module overview table, then one section per module with a lecture table
  (`#`, link, date, slide pages, readings, concepts) and a concept-cluster
  table;
* `lectures/NN.md` — the learner's orientation for one lecture: video links,
  the deck's name, page count and links, the reading list, this lecture's
  concepts (definition, why it matters, related concepts) and the course repo's
  checklist;
* `concepts.md` — every concept by cluster: name, English, lecture link, pages.

Re-running is safe and cheap: a file is rewritten only when its text changed,
and a `lectures/NN.md` whose lecture left the map is removed. Nothing outside
the Markdown directory is deleted, and no other course's data is touched unless
`--all` asks for it. A deck page links into the original PDF (`#page=N`); PDFs
are never converted.

## API

Registered by `deeptutor/modules/manifests/server.json` at `/api/course-map`
with the `learning` auth surface.

| Route | Purpose |
| --- | --- |
| `GET /api/course-map` | Course, modules, lecture rows, counts and progress; `{"configured": false}` for a Space without one |
| `GET /api/course-map/lectures/{n}` | One lecture's hub: videos, slides and outline, readings with rating and status, concepts, checks, native ids, prev/next |
| `GET /api/course-map/md` | The Markdown export's file list (`path`, `title`, `kind`, `lecture`); `{"files": []}` when the Space has none |
| `GET /api/course-map/md?path=lectures/01.md` | That file's raw Markdown as `text/markdown` |
| `PATCH /api/course-map/lectures/{n}/progress` | Merge `status`, `watched`, `slides`, `notes` |
| `PATCH /api/course-map/papers/{paper_id}/progress` | Merge `status` and a 0-5 `rating` |
| `GET /api/course-map/lectures/{n}/pdf` | The slide PDF, path-confined to `source_roots` |

The Markdown routes are read-only and confined to `courses/md/`: `..`, an
absolute path, a non-`.md` name and a symlink pointing out of the export all
answer 404. Progress writes merge into the stored document rather than
replacing it, so two clicks a second apart cannot drop each other's change.

## Importing

`scripts/import_study_space_course_map.py` writes `course_map.json` and, on the
first import, seeds `course_progress.json` from the browser-side study-space
sync snapshot. It is idempotent and reads its inputs read-only; the only files it
writes are the ones above.

```bash
python3 scripts/import_study_space_course_map.py \
  --source-dir <study-space>/viewer/data \
  --data-root <deeptutor data root> \
  --sync-file <study-space>/.data/<user>.json \
  --dry-run            # default: print the reconciliation table, write nothing
# then, once the table reads correctly
python3 scripts/import_study_space_course_map.py ... --apply
```

`--dry-run` reports, per course, the Space it matched, lecture and slide-page
counts, how many decks are already in Immersive Reading, and how many
MasteryTopics, Reading collections, readings and Practice categories were
matched in that Space. `--apply` additionally copies the slide PDFs;
`--no-slides` skips the copies, `--overwrite-progress` replaces learner progress
instead of keeping it, and `--only`, `--space slug=ws_id` narrow or pin the run.

Matching rules worth knowing before changing them:

* a course pairs with a Space whose display name contains its course name
  (the migration appends a description, so `CMU 11-768 · LLM Agents` matches
  `CMU 11-768`, and the shared prefix must reach a course number);
* MasteryTopics, Reading collections and Practice categories are matched on the
  `L01` prefix of their title — that is the label the study-space migration
  writes;
* a reading's `reading_material_id` comes from its file name (falling back to
  the content-hash prefix) in the Space's Reading catalog, so the hub can open
  the paper in Immersive Reading instead of linking to arXiv.

## Frontend

`web/extensions/course-map/` holds the plugin: `pages/` the three routes,
`components/` the views, `api.ts` the client and `availability.ts` the
per-Space answer behind its `workspace-has-course` gate. Their copy is bilingual
and lives in the feature (`components/copy.ts`) rather than in the shared
catalogs: it is one learner's imported course, and the labels exist nowhere
else.

`CourseMapPage` fetches `index.md` and `LectureHubPage` fetches
`lectures/NN.md`; `components/CourseMarkdown.tsx` renders them
(`react-markdown` + GFM + KaTeX). It maps a `.md` link back onto the extension's
routes, drops the document's own H1 because the page header owns the title, and
keeps wide tables inside their own scroll box. The shells keep what Markdown
cannot hold: the page header, the map/graph switch, the progress ring,
lecture status, the watched/slides/notes flags, reading rating and status, the
Mastery/Practice/Notebook links, and the slide PDF (linked, and embedded on
request — never converted).

A reading in that shell opens
`/learning/reading/<collection>?material=<id>&page=<n>`; the reading workspace
switches to that material and jumps to the page. A deck that is not in Reading
falls back to the served PDF at `#page=<n>`.
