# Cross-disciplinary Learning Projects

Learning Projects turn a learner's natural-language goal into one connected
piece of work. A project keeps the requested subjects, explains the transfer
between them, and breaks the final product into assessed milestones.

## What the feature does

1. The learner describes a goal in `/learning/projects`.
2. DeepTutor identifies the subjects and the shared product before it reads
   matching progress.
3. The planner uses assessed Mastery Path objectives as evidence. Journal labels
   and task titles are context. They do not prove mastery.
4. Every milestone must connect at least two subjects. The final milestone must
   connect the full subject graph.
5. Each milestone produces a text, calculation, code or measured-output artifact
   and a separate transfer question.
6. Completion advances only after the submitted artifact passes review and the
   transfer question is correct.

The stored project keeps answer keys in a private workspace-local SQLite store.
The public project response contains choices, criteria and progress, but never
the answer keys.

## Storage and workspace isolation

Project data lives under the active content workspace at
`workspace/learning_projects/projects.sqlite3`. API requests use the same
workspace scope as conversations and the task board. Switching workspaces
changes the project list. Revision numbers protect submissions and replans from
overwriting a newer browser tab.

## Offline example

The New Learning page includes a Transformer attention lab. It is deterministic,
uses local checks and does not require a model. The example demonstrates the
same completion contract as a model-planned project.

## Windows and macOS status

The current implementation is validated on the repository's Windows desktop
path and the local Windows 10/11 environment used for development. The phrase
“Windows 9+” is therefore treated as the available Windows 10/11 target. The
feature itself uses Python, SQLite, Next.js and workspace-relative paths, with no
new Windows-only API.

macOS desktop packaging is deferred. There is no macOS development environment
in this delivery, so the macOS installer, signing and native-window behavior
remain unverified. The browser-level feature code is kept platform-neutral, but
macOS release support must be verified on a Mac before claiming it is ready.

## Local verification

Backend focused checks

```powershell
python -m pytest tests/api/test_learning_projects.py
```

Frontend focused checks

```powershell
cd web
npm run typecheck
npm run architecture:check
npm run i18n:check
npm run contracts:check
npm run test:unit -- tests/learning-dashboard.spec.tsx tests/learning-navigation-filter.spec.tsx tests/learning-navigation.spec.tsx tests/page-sections.spec.ts tests/new-learning-page.spec.tsx --maxWorkers=3
```

The browser flow should use a disposable `DEEPTUTOR_HOME`. It covers creation,
an intentionally failed submission, a passing retry, reload, replan, archive,
restore and the narrow mobile layout.
