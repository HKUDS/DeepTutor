# EduHub — Open-Source Community Skills Catalog

EduHub is the community skills catalog at `deeptutor.info/eduhub/`. Publish and update entries through GitHub pull requests. Each skill lists its own license where the publisher has provided one.

## How to Submit a Skill

Every EduHub skill is a standard [Agent Skills](https://agentskills.io/specification)
folder — the same format Claude, Codex and other compatible agents load. A skill
written for another agent can be submitted as it is, and every EduHub download
unpacks into a folder those agents can use directly.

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
   - `name` / `name_zh` (display titles), `summary` / `summary_zh`, `category`,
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

## Ownership & Security Rules

Every PR touching `eduhub/**` is automatically verified by `.github/workflows/eduhub-ownership.yml`. Every file in a skill folder is governed by that folder's `eduhub.json`:

- **New Skills**: `owner` and `owner_id` must match the GitHub account opening the PR.
- **Updates / Upgrades / Deletions**: only the original author (`owner_id`) can modify, delete, or change `collaborators` for an existing Skill.
- **Collaborators**: users listed in `collaborators` may submit content updates to that Skill, but cannot change ownership or delete it.
- **Maintainers**: repository maintainers listed in `eduhub/MAINTAINERS.json` retain moderation permissions for safety/abuse handling.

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
