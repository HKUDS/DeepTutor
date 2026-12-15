# DeepTutor Public Content (`docs/`)

This directory holds the **public content layer** for the DeepTutor documentation and User Manual. The Astro/Starlight site shell, layout components, styles, EduHub Worker, and Cloudflare deployment pipelines live in the private site repository (`DeepTutor-HKU/opensource-site`), which consumes this directory and `eduhub/` as read-only data according to [docs/contract/site.contract.json](contract/site.contract.json).

| Surface | Role |
| --- | --- |
| `docs/pages/<locale>/docs/` | Documentation pages (published under `/docs/`, `/zh-cn/docs/`, `/ja/docs/`, …). |
| `docs/pages/<locale>/manual/` | Audience-grouped User Manual guides (published under `/manual/`, `/zh-cn/manual/`, …). |
| `docs/media/` | Static screenshots, GIFs, provider icons, and channel icons referenced by Markdown pages. |
| `docs/data/manual-audiences.json` | Machine-readable list of User Manual audience groups. |
| `eduhub/` | Community Agent Skills catalog and packages. |
| `docs-for-dev/` | Internal developer notes. Unpublished and not part of the site. |

The repository root `README.md` is the GitHub project page, not the source of truth for the docs site.

## Content Contract & Rules

- **Pure `.md` only** — `.mdx`, JSX, `import`/`export`, `<script>`, `<iframe>`, `on*` event attributes, and `javascript:` URLs are rejected by `check_content.py` and by the private site build.
- **One language is enough** — Write a page in the language you know. The folder under `docs/pages/` declares its language (see [Languages](#languages)); translations of the same page share the same relative path. No translation is required.
- **Strict frontmatter** — Validated against [docs/contract/frontmatter.schema.json](contract/frontmatter.schema.json). Required fields: `title`, `description` (≤ 240 chars), and `quadrant` (`tutorial`, `how-to`, `reference`, or `explanation`). Optional fields: `sidebar`, `prev`, `next`, `draft`, `contributors`. Unknown fields are rejected.
- **Root-relative links** — Link to docs pages as `/docs/<section>/<page>/` and to media as `/screenshots/dev/<file>`, `/gifs/<file>`, `/provider-icons/<file>`, or `/channel-icons/<file>`. A locale prefix (`/zh-cn/docs/...`) is optional: the site keeps every internal link in the reader's language.

## Languages

The site interface supports the same twelve languages as the repository README. Content folders use these locale codes:

| Folder | Language | Published under |
| --- | --- | --- |
| `en` | English | `/` |
| `zh-cn` | 简体中文 | `/zh-cn/` |
| `zh-tw` | 繁體中文 | `/zh-tw/` |
| `ja` | 日本語 | `/ja/` |
| `es` | Español | `/es/` |
| `fr` | Français | `/fr/` |
| `ar` | العربية | `/ar/` |
| `ru` | Русский | `/ru/` |
| `hi` | हिन्दी | `/hi/` |
| `pt` | Português | `/pt/` |
| `th` | ไทย | `/th/` |
| `pl` | Polski | `/pl/` |

`docs/contract/site.contract.json` is the source of truth for this list. When a page has no version in the reader's language, the site shows an existing version (Chinese readers see the other Chinese script first, everyone else English first) with a notice in the reader's language that links to the other versions and to the contribution guide.

## Contributor credit

Each language version of a page can credit the people who wrote it. The site shows “This page was contributed by …” at the bottom of the page, in the reader's language, with each name linking to `https://github.com/<github>`:

```yaml
contributors:
  - name: Ada Lovelace   # the name to show
    github: ada-l        # GitHub username, without @
```

Ask before adding someone: the credit is public. When translating a page, keep the original contributors and add the translator.

## Layout

```text
docs/
  README.md                         This authoring guide
  contract/
    site.contract.json              Contract version, locales, areas, routes, security policy
    frontmatter.schema.json         JSON Schema for page frontmatter
  pages/
    <locale>/                       en, zh-cn, zh-tw, ja, es, fr, ar, ru, hi, pt, th, pl
      docs/<section>/<page>.md      Documentation pages in that language
      manual/<audience>/<guide>.md  User Manual guides in that language
  media/
    screenshots/                    Product screenshots and SHA-256 manifest
    gifs/                           Lesson GIFs (translations of a page use the same GIFs)
    provider-icons/                 Model provider SVG icons
    channel-icons/                  IM channel SVG icons
  data/
    manual-audiences.json           User Manual audience list
    manual-audiences.schema.json    Schema for manual-audiences.json
  scripts/
    check_content.py                Zero-Node static validator (contract, security, links, locales, media, code-sync)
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
- Adding a new User Manual guide under `docs/pages/<locale>/manual/<audience>/` is picked up automatically by the site sidebar and manual index. Adding a new docs page requires mentioning the desired sidebar group in your PR description so maintainers can add it to the site shell.

### Generated & Synced Reference Pages

- After changing `deeptutor/modules/manifests/*.json` or `deeptutor/api/router_index.json`, run:
  ```bash
  python3 docs/scripts/generate_reference.py
  ```
- `docs/pages/{en,zh-cn}/docs/channels/schema.md` stays hand-written in both locales; `check_content.py` verifies every field declared under `deeptutor/partners/channels/` is documented.
- After changing CLI commands or HTTP/WS routes, regenerate `docs/tests/docs_surface.json` with `python scripts/export_docs_surface.py` and commit it alongside the code change.

### Screenshots & GIFs

- Store screenshots in `docs/media/screenshots/dev/` and reference them as `/screenshots/dev/<name>.png`. Files tracked in `assets/figs/web-dev/manifest.json` must preserve their manifest SHA-256.
- Store lesson GIFs in `docs/media/gifs/` and reference them as `/gifs/<name>.gif`; every translation of a page references the same GIFs.

## Local Validation (No Node.js Needed)

Contributors can verify every content rule locally with Python alone:

```bash
python3 -m pip install "PyYAML==6.0.2" pytest pytest-asyncio
python3 -X utf8 docs/scripts/check_content.py
python3 -X utf8 scripts/validate_eduhub.py
pytest -q docs/tests
```

Pre-commit hooks check page locale folders and Markdown lint automatically:

```bash
pre-commit run docs-locale-layout --all-files
pre-commit run docs-markdownlint --all-files
```

## CI & PR Previews

Every PR touching `docs/` or `eduhub/` runs two checks:

1. **`content-checks`** (this repository): runs `check_content.py`, `validate_eduhub.py`, and `pytest -q docs/tests` with zero secrets.
2. **`site-build`** (private site repository): fetches this PR commit as read-only data, builds the full site, checks links, deploys a Cloudflare Workers preview URL, and posts the preview link + check status back to the PR (including fork PRs).
