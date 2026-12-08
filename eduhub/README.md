# EduHub — Open-Source Community Skills Catalog

EduHub is a **100% open-source, PR-driven** catalog of DeepTutor Skills published directly at `deeptutor.info/eduhub/`.
There is no separate login or admin backend — **GitHub Pull Requests are the submission and update workflow**.

## How to Submit a Skill

1. Create a JSON file under your own GitHub username namespace:
   ```text
   eduhub/skills/<your-github-username>/<skill-slug>.json
   ```
2. Fill in the required fields (see `eduhub/skills/HKUDS/deep-study-starter.json` for a complete example):
   - `slug`: lowercase kebab-case identifier matching the filename (`<skill-slug>`)
   - `owner`: your exact GitHub username (matching the parent directory name)
   - `owner_id`: your immutable numeric GitHub user ID (find it via `https://api.github.com/users/<your-username>`)
   - `collaborators`: optional array of GitHub usernames you authorize to update this Skill
   - `name` / `name_zh`, `summary` / `summary_zh`, `category`, `tags`, `version`, `license`, `repo_url`, `skill_markdown`
3. Open a Pull Request to `dev`.

## Ownership & Security Rules

Every PR touching `eduhub/**` is automatically verified by `.github/workflows/eduhub-ownership.yml`:

- **New Skills**: `owner` and `owner_id` must match the GitHub account opening the PR.
- **Updates / Upgrades / Deletions**: only the original author (`owner_id`) can modify, delete, or change `collaborators` for an existing Skill.
- **Collaborators**: users listed in `collaborators` may submit content updates to that Skill, but cannot change ownership or delete it.
- **Maintainers**: repository maintainers listed in `eduhub/MAINTAINERS.json` retain moderation permissions for safety/abuse handling.
