---
name: content-contributor
description: >-
  Guide a community member's coding agent through contributing content to the
  open DeepTutor site (deeptutor.info) with a GitHub pull request:
  documentation pages, Cookbook guides organized by audience, EduHub
  community skills and interactive HTML lessons, and Projects directory entries. Infer the destination
  from an idea, a file or a URL. Confirm the proposed contribution, prepare
  the files, run the checks and help open a pull request against `dev`.
---

# content-contributor

Use this single entry point for all content contributions to
[`HKUDS/DeepTutor`](https://github.com/HKUDS/DeepTutor). Stay in the same
conversation from the first idea through PR preparation. Never ask the
contributor to choose a skill, copy a second prompt or repeat details.

If the contributor pasted only the starter prompt, ask one short question
in their language, such as “What would you like to share? A sentence, a file
or a link is enough to get started.” Otherwise, use what they already gave
you. Infer the destination in §1 and read the relevant guidance yourself.

Show the proposed change and wait for confirmation before writing files.
For code changes (bug fixes,
features, integrations), use the
[`code-contributor`](https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/code-contributor/SKILL.md)
skill instead.

Four content areas are open to everyone through pull requests:

| Area | What it is | Source in the repo | Live at |
| --- | --- | --- | --- |
| **Docs** | Reference and how-to pages for the app | `docs/pages/<locale>/docs/` | `deeptutor.info/docs/` |
| **Cookbook** | Practical guides grouped by audience | `docs/pages/<locale>/manual/<audience>/` | `deeptutor.info/manual/` |
| **EduHub · Interactives** | Interactive HTML lessons for online and offline use | `eduhub/interactives/<github-username>/<slug>/` | `deeptutor.info/eduhub/?type=interactives` |
| **EduHub · Skills** | Reusable `SKILL.md` playbooks people import into DeepTutor | `eduhub/skills/<github-username>/<skill-name>/` | `deeptutor.info/eduhub/` |
| **Projects** | Community GitHub projects related to DeepTutor | `projects/entries/<owner>/<repository>.json` | `deeptutor.info/projects/` |

**How content goes live:** PR to `dev` → public `content-checks` + private `site-build` preview link → a maintainer merges into `dev` → the next published DeepTutor release deploys the site. Contributors never deploy anything.

Talk to the contributor in the language they use. Keep the repo's own text in
the language each file requires.

---

## 0. Ground rules

- **Target `dev`.** Never open a PR against `main`.
- **One topic per PR.** Don't touch files that the contribution does not need:
  no drive-by formatting, no changes to code, workflows or lockfiles.
- **One language is enough for Docs and Manual.** Don't ask the contributor
  to write several languages, and don't machine-translate their page into
  other languages for them. See [Languages](#languages) below.
- **EduHub and Projects require an English card summary.** If the contributor
  gives you a description in another language, keep it in `summaries` under
  its locale key and draft an accurate English `summary` for their approval.
  Show both before writing. English alone is sufficient. Read the
  [catalog language rules](https://github.com/HKUDS/DeepTutor/blob/dev/eduhub/README.md#catalog-languages)
  for locale keys and fallback behavior. This applies to catalog copy only.
  Keep the skill instructions and project source in their original language.
- **Describe the real product.** UI names (menus, buttons, modes) must match
  the app. Copy them from existing docs pages (e.g.
  `docs/pages/en/docs/learning-workspace/`) or from
  `web/locales/en/app.json` / `web/locales/zh/app.json`. Never invent a
  feature, a button or a setting. If you cannot confirm something, say so
  and ask the contributor.
- **The contributor stays in control.** You may read files, create branches,
  edit files and run local checks. **Ask before** `git push`, creating or
  editing a PR, or any destructive git command.
- **Never commit secrets**, personal data, or runtime settings
  (`data/user/settings/*.json`, `.env`).

### Languages

A Docs or Cookbook page is written in **one** language. The folder it lives in
under `docs/pages/` is how the contributor marks that language:

| Folder (`<locale>`) | Language |
| --- | --- |
| `en` | English |
| `zh-cn` | 简体中文 (Simplified Chinese) |
| `zh-tw` | 繁體中文 (Traditional Chinese) |
| `ja` | 日本語 |
| `es` | Español |
| `fr` | Français |
| `ar` | العربية |
| `ru` | Русский |
| `hi` | हिन्दी |
| `pt` | Português |
| `th` | ไทย |
| `pl` | Polski |

(`docs/contract/site.contract.json` → `locales` is the authoritative list.)

- **Ask** which language the contributor will write in, unless it is obvious
  from how they talk to you. Confirm it together with the outline.
- **New page:** put it under that language's folder only.
- **Translating an existing page** is a welcome contribution on its own: copy
  it to the **same relative path** under the new language's folder and
  translate it there. Keep `sidebar.order`, links and images identical.
- **Improving an existing page:** edit the version in the contributor's
  language. Leave versions in languages they don't write untouched, and list
  them in the PR description as possibly needing an update.

Readers whose language has no version of a page see an existing version, with
a notice in their language that links to the other versions and invites them
to contribute one. So a single-language page is complete as it is.

---

## 1. Workflow

1. **Identify the intended result.** Use the matching section below and
   consult its reference in the checkout or via the linked guide.
   - Explain a feature or setting → **Docs** (§2, [authoring guide](https://github.com/HKUDS/DeepTutor/blob/dev/docs/README.md)).
   - Teach a specific audience how to complete a task → **Cookbook** (§3, [manual guide](https://github.com/HKUDS/DeepTutor/blob/dev/docs/README.md#authoring-guidelines)).
   - Publish a reusable workflow people can install, including an existing
     `SKILL.md` → **EduHub** (§4, [skill submission](https://github.com/HKUDS/DeepTutor/blob/dev/eduhub/README.md)).
   - Share an HTML simulation, visual explanation or interactive lesson →
     **EduHub Interactives** (§4.2).
   - Recommend a public repository, including someone else's project →
     **Projects** (§4.1, [directory submission](https://github.com/HKUDS/DeepTutor/blob/dev/projects/README.md)).

   Ask only for missing details. For example, if a repository contains
   a skill and the intent is unclear, ask whether the contributor wants
   people to install the skill or discover the project. Confirm the
   destination with the draft. Apply page language and credit rules only
   to Docs and Cookbook.
2. **Look for existing content first.** Search the repo (`grep -ri`) and the live
   site. Prefer improving an existing page over adding a near-duplicate.
3. **Get the repo.** If there is no local checkout:
   ```bash
   gh repo fork HKUDS/DeepTutor --clone   # or fork on github.com, then git clone
   cd DeepTutor
   git remote add upstream https://github.com/HKUDS/DeepTutor.git 2>/dev/null || true
   git fetch upstream dev
   git checkout -b <docs|manual|eduhub|projects>/<short-topic> upstream/dev
   ```
   With an existing clone, fetch `dev` from the upstream remote and branch from it.
4. **Draft, show, then write.** Show the contributor the outline (and for short
   content, the full text) before writing files. Apply their feedback.
5. **Ask how they want to be credited** (Docs and Manual, see
   [§5](#5-credit-on-the-page)) and record the answer in the frontmatter.
6. **Run the checks** in [§6](#6-check-before-the-pr) and go through the
   compliance list in [§7](#7-compliance-check-before-the-pr).
7. **Commit** on the branch with a conventional message (see §8).
8. **Ask, then push and open the PR** against `dev` with the template in §8.

---

## 2. Docs pages

**Path.** `docs/pages/<locale>/docs/<section>/<page>.md`, where `<locale>`
is the folder of the language the page is written in (see
[Languages](#languages)). A translation uses the same `<section>/<page>.md`
under its own folder. Pure `.md` only — `.mdx`, JSX, `import`/`export`, and
raw scripts are forbidden by `docs/contract/site.contract.json`.

**Frontmatter** (required; validated against `docs/contract/frontmatter.schema.json`):

```yaml
---
title: Short page title
description: One sentence that says what the reader will be able to do.
quadrant: how-to   # one of: tutorial, how-to, reference, explanation
contributors:      # optional; see §5 — only with the contributor's consent
  - name: Ada Lovelace
    github: ada-l
---
```

- `tutorial` — a guided first experience (`docs/learn/`).
- `how-to` — steps for a specific goal.
- `reference` — facts to look up (settings, commands, APIs).
- `explanation` — background and the "why".

**Adding a new page:** note the suggested sidebar group and label in the PR
description — maintainers wire new docs sidebar entries in the site shell
repository when reviewing the PR. Editing or translating an existing page
needs no sidebar change.

**Writing.** Lead with what the reader can do. Use numbered steps, one action
per step, and put UI paths in bold (`**Learning → Practice**`). Link to other
pages with root-relative URLs such as `/docs/get-started/models/`, ending with
`/`. A locale prefix is not needed: the site keeps links in the reader's
language.

**Images.** Screenshots referenced as `/screenshots/dev/<name>` and GIFs as
`/gifs/<name>` must exist in the repo, and every translation of a page must
reference the same GIFs. If you need new images, ask a maintainer in the PR
rather than adding binary files yourself.

---

## 3. Cookbook guides

The manual is grouped by audience. Each guide is one plain Markdown file; the
layout, sidebar, manual home page and previous/next links are generated
automatically. **No components, no imports, no config changes.**

| Audience | Folder (`<audience>`) |
| --- | --- |
| Kindergarten (written for parents) | `kindergarten` |
| Primary school | `primary` |
| Middle school | `middle-school` |
| High school | `high-school` |
| University students | `university` |
| Researchers | `researchers` |
| Lifelong learners | `lifelong` |

The list lives in `docs/data/manual-audiences.json`. Adding a **new audience**
means editing that JSON file — propose it in an issue or the PR description
first.

**Path.** `docs/pages/<locale>/manual/<audience>/<guide-slug>.md`, in the
folder of the language the guide is written in. The audience list is shared by
every language.

**Template:**

```markdown
---
title: Getting into a new field
description: Compile your reading into a book you can talk to, then review for a few minutes each day.
quadrant: how-to
sidebar:
  order: 2   # position within the audience; look at sibling files
contributors:  # optional; see §5
  - name: Ada Lovelace
    github: ada-l
---

Optional one-line note on who drives the app or when this guide helps.

## First task, phrased as what the learner does

1. Where to go, with the exact UI path in bold.
2. What to type or choose, with a concrete example in quotes: “…”.
3. How to check the result yourself.

[Link text to the related docs page](/docs/...)

## Second task

1. …

[Link text](/docs/...)
```

Guidelines:

- One guide = one learner situation, usually **two `##` tasks** of 3–4 steps.
- Write for the audience: short sentences for kindergarten/primary (and
  address the parent when a child can't drive the app); precise terms for
  researchers.
- Every task ends with a link to the docs page that explains the feature.
- Encourage learning, not answer copying: hints first, then checking.

---

## 4. EduHub skills

An EduHub skill is a standard [Agent Skills](https://agentskills.io/specification)
folder plus a catalog card. A skill written for Claude, Codex or another
compatible agent can be copied in as it is.

If the skill is in the contributor's DeepTutor library, **Share to EduHub** there
does all of this section for them. Use the steps below when they work outside
DeepTutor or the skill is too large to share from it.

**Path:** `eduhub/skills/<your-github-username>/<skill-name>/`. Use the
contributor's GitHub username **exactly as GitHub shows it** (the namespace
folder must match the `owner` field). See `eduhub/skills/HKUDS/deep-study-starter/`.

```text
<skill-name>/
├── SKILL.md       # the skill
├── eduhub.json    # the catalog card
└── references/ scripts/ assets/   # optional
```

**`SKILL.md` frontmatter** (Agent Skills spec — nothing else is allowed at the top level):

| Field | Rule |
| --- | --- |
| `name` | required; 1–64 chars of `a-z`, `0-9`, single hyphens; equals the folder name |
| `description` | required; ≤ 1024 chars; what it does **and** when to use it |
| `license` | optional |
| `compatibility` | optional; ≤ 500 chars |
| `allowed-tools` | optional; space-separated string |
| `metadata` | optional; string keys and string values — put any extra field here |

Support files must be text, Markdown, scripts or data (no binaries, caches or
dotfiles), ≤ 1 MB each, ≤ 500 files / 20 MB in total.

**`eduhub.json` fields:**

| Field | Rule |
| --- | --- |
| `owner` | the PR author's GitHub username (= namespace folder) |
| `owner_id` | the PR author's numeric GitHub ID: `gh api users/<username> --jq .id` or `https://api.github.com/users/<username>` |
| `collaborators` | optional list of GitHub usernames allowed to update it |
| `name`, `name_zh` | display titles (English, Chinese) |
| `summary`, `summaries` | English description required. Other languages are optional. Existing `summary_zh` is accepted for Chinese. |
| `category` | the first-level EduHub track, one of `academics` (subjects, problem solving, paper reading, study methods, exam prep), `skills-interests` (coding, languages, arts, career skills, hobbies), `educators` (lesson prep, question writing, grading, course design) or `companions` (study partners, personas, habits, emotional support); stays out of `SKILL.md` |
| `tags` | list of non-empty strings; finer topics such as `research`, `math`, `coding`, `writing` or `study` go here |
| `version` | semantic version, e.g. `1.0.0`; bump it on every update |
| `license` | e.g. `MIT`, `Apache-2.0`, `CC-BY-4.0` |
| `repo_url` | optional, must start with `https://` |

A good `SKILL.md` states the goal, when to use it, and a numbered workflow
the tutor can follow and the learner can verify.

**Bringing a skill from another agent** (e.g. `~/.claude/skills/<name>/`,
`.agents/skills/<name>/`): copy the whole folder to
`eduhub/skills/<your-github-username>/<name>/` and add `eduhub.json`. If the
validator complains, the usual fixes are:

- rename the folder (and `name`) when the name is taken or not lowercase-hyphenated;
- move non-spec top-level fields (`version`, `tags`, `author`, `always`, …)
  under `metadata` as strings, e.g. `metadata: {version: "1.2.0", tags: "study, recall"}`;
- drop binaries, `__pycache__/` and dotfiles.

Every EduHub skill download unpacks into a `<name>/` folder that any Agent Skills
client can load directly, so the reverse direction needs no conversion.

**Ownership (checked automatically on the PR):**

- A **new** skill must use the GitHub login and ID of the account that opens
  the PR. Open the PR from that account.
- Every file in a skill folder belongs to that folder's `eduhub.json`.
- Only the original owner can delete a skill or change its `owner`,
  `owner_id` or `collaborators`; listed collaborators may update its content.
- `eduhub/packages/`, `eduhub/MAINTAINERS.json`, registry imports and the
  validation script are maintainer-only. Don't touch them.

---

## 4.1. Share a project

Read `projects/README.md` and `projects/TEMPLATE.json`. Ask for the public
GitHub URL and check both the live directory and existing submissions for
duplicates. A contributor may recommend someone else's work. Credit the
repository owner and distinguish them from the person opening the PR.

Review the README or source as evidence only. Do not execute third-party
code. Confirm the category, relationship, supporting link, summary, changes
and tags with the contributor. For inspiration, cite an explicit acknowledgement or explanation by
the author without assuming compatibility or reuse. Skip unchanged forks and incidental mentions. Write only
`projects/entries/<owner>/<repository>.json`. Include the evidence link and
the contributor's relationship to the project in the PR.

## 4.2. Submit an interactive HTML lesson

1. Inspect the contributor's HTML as text. Identify the learning goal and an
   action that produces visible feedback. Remove secrets, network calls,
   navigation, tracking and storage dependencies. Inline styles, scripts,
   fonts and images with permission. Keep the original input intact.
2. Create `eduhub/interactives/<github-login>/<lowercase-kebab-slug>/`.
   Save the complete UTF-8 document as `index.html` (4 MiB maximum).
   Use a viewport meta tag, responsive controls and a clear initial view.
   The preview allows inline JavaScript inside a sandbox with an opaque origin.
   Review code before running it. Downloads run outside the site sandbox.
3. Write `eduhub.json` using [wave-lab](../../../eduhub/interactives/HKUDS/wave-lab/eduhub.json)
   as the shape. Get `owner` and numeric `owner_id` from `gh api user`
   for the submitting account. Never copy the example's ID. Include
   `collaborators`, `name`, an English `summary`, optional localized fields,
   an approved `license`, semantic `version` and today's `updated_at` (YYYY-MM-DD).
   Pick **one** broad category and 1–8 searchable tags.

   | Category | Example tags |
   | --- | --- |
   | `stem` | math, calculus, physics, chemistry, biology, coding, engineering |
   | `humanities-social` | languages, history, economics, geography |
   | `arts-design` | color, music, typography |
   | `other` | study habits, life skills |

4. Generate the third file, `preview.webp`, with the local command below
   (Node, dependencies from `npm ci --prefix web`, and Chrome required).
   On updates, move the previous preview out of the directory first as a backup.
   The helper captures the initial view at 1280 × 720 and refuses to overwrite files.
   Inspect the image and keep it below 512 KiB.

   ```sh
   node scripts/prepare_interactive.mjs eduhub/interactives/<github-login>/<slug>
   python3 -X utf8 scripts/validate_eduhub.py
   ```

5. Test at desktop and phone widths. Open the file offline and exercise
   the controls. Include the action and expected result in the PR to `dev`.
   Submit only the three files in the lesson folder. Leave the Skills index
   and the website repository alone.

## 5. Credit on the page

Each Docs and Cookbook page can show, at the bottom, “This page was
contributed by **<name>**” in the reader's language, with the name linking to
the contributor's GitHub profile. Before you commit, **ask** — don't assume:

1. Tell the contributor: if the PR is merged, the site will show their name at
   the bottom of this page, linked to their GitHub profile.
2. Ask **what name they want shown** (a real name, a nickname or their GitHub
   username are all fine) and whether they want the credit at all.
3. Get their GitHub username from `gh api user --jq .login` when `gh` is
   signed in to their account, otherwise ask them. Use the login without `@`
   or a URL; it should be the account that opens the PR.
4. Add them to `contributors` in the frontmatter of the file they wrote:

   ```yaml
   contributors:
     - name: <the name they chose>
       github: <their GitHub username>
   ```

- They decline → leave `contributors` out. That is fine.
- **Translation:** keep the original page's `contributors` and append the
  translator, so both are credited on the translated version.
- **Improving an existing page:** keep the existing entries. Append the
  contributor only for a substantial content change (not a typo fix), and
  only if they agree.
- `contributors` belongs to one language version: credit people in the file
  they wrote or translated.
- EduHub skills and lessons are credited through `owner` in `eduhub.json` instead.

---

## 6. Check before the PR

From the repository root (Python only — no Node.js required):

```bash
python3 -m pip install pyyaml                     # once; validates YAML frontmatter
python3 -X utf8 docs/scripts/check_content.py     # Docs / Manual: contract, security, links, locales, credit, media
python3 -m pip install fast-langdetect==0.2.5
export CHECK_CATALOG_LANGUAGE=1
python3 -X utf8 scripts/validate_eduhub.py        # EduHub: skills and HTML lessons
python3 -X utf8 scripts/validate_projects.py      # Projects: paths and metadata
pytest -q docs/tests                              # Contract tests against exported CLI/API surface
```

Confirm `git status` lists only the files you meant to add or change. Once you
open the PR, CI automatically runs `content-checks` and builds a live
Cloudflare Workers preview URL (`site-build`) so you can inspect the rendered
pages.

---

## 7. Compliance check before the PR

Go through this list with the person and fix anything that fails:

- [ ] Base branch is **`dev`**, never `main`.
- [ ] One topic; `git status` / `git diff --stat` show only the files this
      contribution needs.
- [ ] Docs and Manual: each file sits under the folder of the language it is
      written in (translations at the same relative path), with `title`,
      `description` and `quadrant` frontmatter.
- [ ] Docs and Manual: you asked the contributor about credit; `contributors`
      holds the name they chose and their GitHub username, or is left out
      because they declined. Existing entries are kept.
- [ ] Every UI name, menu path and feature described matches the current app
      (checked against existing docs or `web/locales/*/app.json`).
- [ ] Links are root-relative (`/docs/...`) and resolve.
- [ ] HTML lesson: verify offline interaction, preview, broad category and tags.
- [ ] EduHub skill: the folder holds `SKILL.md` + `eduhub.json` (+ optional support
      files); `SKILL.md` frontmatter uses only the Agent Skills fields and its
      `name` equals the folder name.
- [ ] EduHub: `owner` / `owner_id` belong to the account that will open the
      PR; `version` bumped for updates; `license` set.
- [ ] EduHub and Projects: verify the English summary and compare it with any translations.
- [ ] Projects: verify the repository, evidence, directory and owner credit.
- [ ] `check_content.py`, `validate_eduhub.py` and `validate_projects.py` pass.
- [ ] No secrets, personal data or unrelated changes. The only binary allowed
      for an HTML lesson is its generated `preview.webp`.

---

## 8. Commit and pull request

Commit message:

- `docs: <what changed>` for Docs (`docs(<locale>): translate <page>` for a translation)
- `docs(manual): add <guide> for <audience>` for the Manual
- `feat(projects): add <owner>/<repository>` for Projects
- `feat(eduhub): add <skill-name>` / `fix(eduhub): update <skill-name>` for EduHub

After the contributor confirms, push the branch to their fork and open the PR
against **`HKUDS/DeepTutor:dev`**:

```bash
git push -u origin <branch>
gh pr create --repo HKUDS/DeepTutor --base dev --title "<commit-style title>" --body-file <file>
```

PR body:

```markdown
## What
<one or two sentences: the page/guide/skill/project and who it helps>

## Files
- <path>
<!-- Projects: include the public repository URL, evidence link and affiliation. -->
<!-- EduHub: list the lesson or skill folder, e.g. eduhub/skills/<user>/<skill-name>/ -->

## Language
<locale> (<language>). Other language versions of this page that may need an update: <list or "none">

## Credit
<name shown on the page> (@<github>) — or "no credit requested"

## Checks
- [x] `python3 -X utf8 docs/scripts/check_content.py`
- [x] `python3 -X utf8 scripts/validate_eduhub.py`
- [x] `python3 -X utf8 scripts/validate_projects.py`
```

After opening the PR:

- Both `content-checks` (public) and `site-build` (private preview build) run
  automatically and post a live Cloudflare Workers preview link on the PR
  (including PRs opened from forks).
- First-time contributors may wait for a maintainer to approve CI runs.
- Address review comments with new commits on the same branch.
- Once merged into `dev`, the content goes live with the next DeepTutor
  release, with their credit at the bottom of the page if they asked for it.
  Tell the contributor this so they know what to expect.
