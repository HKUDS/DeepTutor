# DeepTutor Public Content (`docs/`)

This directory holds the **public content layer** for the DeepTutor documentation and User Manual. The Astro/Starlight site shell, layout components, styles, EduHub Worker, and Cloudflare deployment pipelines live in the private site repository (`DeepTutor-HKU/opensource-site`), which consumes this directory and `eduhub/` as read-only data according to [docs/contract/site.contract.json](contract/site.contract.json).

| Surface | Role |
| --- | --- |
| `docs/pages/{en,zh-cn}/docs/` | Documentation pages (published under `/docs/` and `/zh-cn/docs/`). |
| `docs/pages/{en,zh-cn}/manual/` | Audience-grouped User Manual guides (published under `/manual/` and `/zh-cn/manual/`). |
| `docs/media/` | Static screenshots, GIFs, provider icons, and channel icons referenced by Markdown pages. |
| `docs/data/manual-audiences.json` | Machine-readable list of User Manual audience groups. |
| `eduhub/` | Community Agent Skills catalog and packages. |
| `docs-for-dev/` | Internal developer notes. Unpublished and not part of the site. |

The repository root `README.md` is the GitHub project page, not the source of truth for the docs site.

## Content Contract & Rules

- **Pure `.md` only** — `.mdx`, JSX, `import`/`export`, `<script>`, `<iframe>`, `on*` event attributes, and `javascript:` URLs are rejected by `check_content.py` and by the private site build.
- **Bilingual parity** — Every English page under `docs/pages/en/` must have a mirrored Simplified Chinese page at the same relative path under `docs/pages/zh-cn/`.
- **Strict frontmatter** — Validated against [docs/contract/frontmatter.schema.json](contract/frontmatter.schema.json). Required fields: `title`, `description` (≤ 240 chars), and `quadrant` (`tutorial`, `how-to`, `reference`, or `explanation`). Optional fields: `sidebar`, `prev`, `next`, `draft`. Unknown fields are rejected.
- **Root-relative links** — Link to docs pages as `/docs/<section>/<page>/` (English) or `/zh-cn/docs/<section>/<page>/` (Chinese), and to media as `/screenshots/dev/<file>`, `/gifs/<file>`, `/provider-icons/<file>`, or `/channel-icons/<file>`.

## Layout

```text
docs/
  README.md                         This authoring guide
  contract/
    site.contract.json              Contract version, locales, areas, routes, security policy
    frontmatter.schema.json         JSON Schema for page frontmatter
  pages/
    en/
      docs/<section>/<page>.md      English documentation pages
      manual/<audience>/<guide>.md  English User Manual guides
    zh-cn/
      docs/<section>/<page>.md      Simplified Chinese documentation pages
      manual/<audience>/<guide>.md  Simplified Chinese User Manual guides
  media/
    screenshots/                    Product screenshots and SHA-256 manifest
    gifs/                           Lesson GIFs (must match across EN and ZH)
    provider-icons/                 Model provider SVG icons
    channel-icons/                  IM channel SVG icons
  data/
    manual-audiences.json           User Manual audience list
    manual-audiences.schema.json    Schema for manual-audiences.json
  scripts/
    check_content.py                Zero-Node static validator (contract, security, links, parity, media, code-sync)
    generate_reference.py           Regenerate capabilities & HTTP route index pages
  tests/
    docs_surface.json               Exported CLI/API surface snapshot
    test_doc_contracts.py           Verifies documented CLI commands & HTTP routes exist
    test_check_content.py           Unit tests for check_content.py
    test_eduhub_ownership.py        EduHub PR ownership tests
```

## Authoring Guidelines

### Diátaxis Quadrants

Every page sets exactly one `quadrant` in frontmatter:

| Value | Job |
| --- | --- |
| `tutorial` | One path to a first success. After each key step, say what the reader should see. |
| `how-to` | Concrete steps for one task. Link out for theory and full parameter lists. |
| `reference` | Parameters, schemas, and catalogs. Prefer generated code sources over duplicate prose. |
| `explanation` | How a design fits together. No step-by-step procedures. |

### Voice & Accuracy

- Use active voice, short sentences, and concrete UI labels matching `web/locales/{en,zh}/app.json`.
- Avoid filler qualifiers like "simply", "just", "easy", "easily", "obviously" (or 只需, 很容易, 轻松, 显然).
- Settings live in `data/user/settings/*.json` (**Settings → Models & services** / 设置 → 模型与服务).
- Quote any frontmatter `description` that contains a colon.
- Adding a new User Manual guide under `docs/pages/{en,zh-cn}/manual/<audience>/` is picked up automatically by the site sidebar and manual index. Adding a new docs page requires mentioning the desired sidebar group in your PR description so maintainers can add it to the site shell.

### Generated & Synced Reference Pages

- After changing `deeptutor/modules/manifests/*.json` or `deeptutor/api/router_index.json`, run:
  ```bash
  python3 docs/scripts/generate_reference.py
  ```
- `docs/pages/{en,zh-cn}/docs/channels/schema.md` stays hand-written in both locales; `check_content.py` verifies every field declared under `deeptutor/partners/channels/` is documented.
- After changing CLI commands or HTTP/WS routes, regenerate `docs/tests/docs_surface.json` with `python scripts/export_docs_surface.py` and commit it alongside the code change.

### Screenshots & GIFs

- Store screenshots in `docs/media/screenshots/dev/` and reference them as `/screenshots/dev/<name>.png`. Files tracked in `assets/figs/web-dev/manifest.json` must preserve their manifest SHA-256.
- Store lesson GIFs in `docs/media/gifs/` and reference them as `/gifs/<name>.gif` identically in English and Chinese pages.

## Local Validation (No Node.js Needed)

Contributors can verify every content rule locally with Python alone:

```bash
python3 -m pip install "PyYAML==6.0.2" pytest pytest-asyncio
python3 -X utf8 docs/scripts/check_content.py
python3 -X utf8 scripts/validate_eduhub.py
pytest -q docs/tests
```

Pre-commit hooks check staged locale parity and Markdown lint automatically:

```bash
pre-commit run docs-locale-parity --all-files
pre-commit run docs-markdownlint --all-files
```

## CI & PR Previews

Every PR touching `docs/` or `eduhub/` runs two checks:

1. **`content-checks`** (this repository): runs `check_content.py`, `validate_eduhub.py`, and `pytest -q docs/tests` with zero secrets.
2. **`site-build`** (private site repository): fetches this PR commit as read-only data, builds the full site, checks links, deploys a Cloudflare Workers preview URL, and posts the preview link + check status back to the PR (including fork PRs).

<!-- preview-check -->
