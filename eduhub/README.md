# EduHub — Community Skills and Interactive Lessons

EduHub is the community learning catalog at `deeptutor.info/eduhub/`. Publish and update entries through GitHub pull requests. Each skill lists its own license where the publisher has provided one.

## Use EduHub from Any Agent

Point your agent at the [eduhub skill](../.github/skills/eduhub/SKILL.md). It
covers searching, recommending and downloading resources, and leads to the
contribution guide. **Use in your agent** on the EduHub page has a prompt to copy.

## How to Submit an Interactive HTML Lesson

Give your HTML file to an agent with the
[content-contributor skill](../.github/skills/content-contributor/SKILL.md#42-submit-an-interactive-html-lesson).
Ask it to prepare an EduHub interactive, generate a preview, verify offline
interaction, and prepare a pull request against `dev`.

Each [lesson](interactives/HKUDS/wave-lab/) lives in
`eduhub/interactives/<github-login>/<slug>/` with three files.

- `index.html` is a self-contained UTF-8 document up to 4 MiB. Inline all
  resources. Test without network, cookies, local storage or external frames.
- `eduhub.json` credits the submitting GitHub account and numeric ID. Use the
  example fields, an English summary, a license and a YYYY-MM-DD update date.
  Choose one of `stem`, `humanities-social`, `arts-design` or `other`.
  Use 1–8 tags for subjects such as math, physics, economics or color.
- `preview.webp` is a 1280 × 720 screenshot up to 512 KiB. After reviewing
  the lesson code, run `node scripts/prepare_interactive.mjs <lesson-directory>`
  locally with Chrome and the dependencies installed via `npm ci --prefix web`.

Run `python3 scripts/validate_eduhub.py` before submission. Reviewers should
inspect scripts and verify the controls and screenshot before merging.
The website previews lessons in a sandbox and downloads the original file.
Only open downloaded HTML from authors you trust. After the site is published,
DeepTutor's chat can find a lesson by its name, summary and tags and open it in
the same kind of sandbox.

## How to Submit a Skill

Every EduHub skill is a standard [Agent Skills](https://agentskills.io/specification)
folder — the same format Claude, Codex and other compatible agents load. A skill
written for another agent can be submitted as it is, and every EduHub skill download
unpacks into a folder those agents can use directly.

The shortest way is **Share to EduHub** in DeepTutor's skill library. It files an
issue under your GitHub name, and [a workflow](../.github/workflows/eduhub-share.yml)
turns it into a pull request. To prepare the pull request yourself:

1. Create a folder under your own GitHub username namespace:
   ```text
   eduhub/skills/<your-github-username>/<skill-name>/
   ├── SKILL.md        # required: the skill itself
   ├── eduhub.json     # required: the catalog card
   └── references/ scripts/ assets/ ...   # optional support files
   ```
2. Write `SKILL.md` with spec frontmatter (see `eduhub/skills/HKUDS/deep-study-starter/`):
   ```markdown
   ---
   name: <skill-name>            # equals the folder name
   description: What the skill does and when to use it.
   license: MIT                  # optional
   metadata:                     # optional, string values only
     tags: study, recall
   ---

   # Instructions ...
   ```
   - `name`: 1–64 characters of `a-z`, `0-9` and single hyphens, no leading or
     trailing hyphen, identical to the folder name.
   - `description`: 1–1024 characters; say both what it does and when to use it.
   - Only `name`, `description`, `license`, `compatibility` (≤ 500 characters),
     `allowed-tools` and `metadata` are allowed. Put anything else under
     `metadata` as strings.
   - Support files must be text, Markdown, scripts or data files (no binaries,
     caches or hidden files), at most 1 MB each, 500 files and 20 MB in total.
3. Fill in `eduhub.json`:
   - `owner`: your exact GitHub username (matching the namespace directory)
   - `owner_id`: your immutable numeric GitHub user ID (find it via `https://api.github.com/users/<your-username>`)
   - `collaborators`: optional array of GitHub usernames you authorize to update this Skill
   - `name` / `name_zh` (display titles), required English `summary`, optional [translations](#catalog-languages), `category`,
     `tags`, `version`, `license`, optional `repo_url`
   - `category` is the skill's first-level EduHub track, one of:

     | Value | Track | Covers |
     | --- | --- | --- |
     | `academics` | Academics · 学业辅导 | subjects, problem solving, paper reading, study methods, exam prep |
     | `skills-interests` | Skills & Interests · 兴趣与技能 | coding, languages, arts, career skills, hobbies |
     | `educators` | For Educators · 教育者工具 | lesson prep, question writing, grading, course design, classroom tools |
     | `companions` | Companions · 成长陪伴 | study partners, personas, habit building, emotional support |

     Put finer topics such as `research`, `math`, `coding`, `writing` or
     `study` in `tags`. The track lives only in `eduhub.json`; `SKILL.md`
     keeps the standard Agent Skills frontmatter.
4. Run `python3 scripts/validate_eduhub.py` (needs PyYAML) and open a Pull Request to `dev`.

Bump `version` whenever you change the folder.

## Catalog languages

Every skill, lesson and project needs an English `summary` for readers without a translation.
The instructions and source material may be in any language. If you wrote
your description in another language, keep it in `summaries` and add an English
version in `summary`. For example, these fields belong in the catalog entry.

```json
{
  "summary": "Turn class notes into practice questions.",
  "summaries": {
    "zh": "把课堂笔记整理成练习题。",
    "ja": "授業のノートから練習問題を作ります。"
  }
}
```

The site looks for the exact page locale, then English. Chinese pages also accept
`zh` as a shared translation after `zh-cn` or `zh-tw`. Other supported keys are
`ja`, `es`, `fr`, `ar`, `ru`, `hi`, `pt`, `th` and `pl`. The older fields
`summary_zh` (skills and lessons) and `summaryZh` (projects) still work in place of `summaries.zh`.

Content Checks validates these fields and flags likely non-English defaults
with an offline language model. To run the same language check locally, install
`fast-langdetect==0.2.5` and set `CHECK_CATALOG_LANGUAGE=1` when running the
validator. A reviewer checks accuracy, especially for short or mixed-language
descriptions. Maintainers keep English translations for older releases in
`legacy-summaries.json`, matched by version and source text hash. New versions
must include their own English summary.

## Ownership & Security Rules

Every PR touching `eduhub/**` is automatically verified by `.github/workflows/eduhub-ownership.yml`. Every file in a skill or lesson folder is governed by that folder's `eduhub.json`:

- **New skills and lessons**: `owner` and `owner_id` must match the GitHub account opening the PR. For a skill shared from DeepTutor, that is the account that opened the issue.
- **Updates / Upgrades / Deletions**: only the original author (`owner_id`) can modify, delete, or change `collaborators` for an existing resource.
- **Collaborators**: users listed in `collaborators` may submit content updates to that resource, but cannot change ownership or delete it.
- **Maintainers**: repository maintainers listed in `eduhub/MAINTAINERS.json` retain moderation permissions for safety/abuse handling.

## Reviewing a skill shared from DeepTutor

The pull request comes from `github-actions[bot]`, on the branch
`eduhub-share/<GitHub user ID>/<skill>`. It names the person who shared the
skill, the issue, the version and any scripts. Only that person's folder can change.

1. Read `SKILL.md` and every script. An agent follows them once they are installed.
2. The workflow has already checked the catalog rules and the ownership. GitHub
   starts no other checks for a pull request opened by a workflow. Close the pull
   request and open it again to run them.
3. Merge it, or explain in the issue what has to change and close it. Sharing
   again updates a pull request that is still open. The branch of a merged one is
   deleted automatically.

If the workflow run fails, the issue stays open. Run the job again after fixing the cause.

## Imported registry releases

The catalog includes the 89 skills from the previous EduHub registry. GitHub
publishers retain their numeric IDs. The `registry.official.*` and
`registry.google.*` directories preserve the other publishers’ original handles
without assigning ownership to an unrelated GitHub account.

The `registry_release` field in `eduhub.json` records the original slug,
publisher, versions, tags, and the SHA-256 of the downloaded release.

A release with a verified redistribution license is unpacked into its skill
folder with its frontmatter rewritten to the Agent Skills specification (`name`
set to the folder name, other fields moved under `metadata`) and published as a
new patch version. The unchanged original ZIP stays in `eduhub/packages/` and
remains downloadable as the original version. For other releases, the record
holds only `eduhub.json`, and the catalog links to the original versioned
download.

To publish a new version of an imported skill, edit its folder and bump its
version while keeping `registry_release` intact.
