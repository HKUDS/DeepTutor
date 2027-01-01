---
title: Contributing
description: How to contribute code, docs, or bug fixes to DeepTutor — branching, setup, and the PR checklist.
quadrant: how-to
---

Thanks for your interest in contributing to DeepTutor. We recruit triagers and maintainers; roles and application details are in [`CONTRIBUTING.md`](https://github.com/HKUDS/DeepTutor/blob/main/CONTRIBUTING.md) at the repo root.

## Roadmap

DeepTutor's roadmap is tracked in the open at [`HKUDS/DeepTutor#498`](https://github.com/HKUDS/DeepTutor/issues/498). Use that issue to see what is planned, vote on priorities, or propose new work before starting a larger contribution.

## Where to target your PR

**Target `dev` for all contributions.** `main` moves only at release time.

| Branch | Use for |
|--------|---------|
| `dev` | Default target — features, refactors, bug fixes, API/config changes |
| `main` | Release branch — PRs targeting it are retargeted to `dev` |

Discuss feature changes first; keep each PR focused.

## Quick start

[Fork DeepTutor](https://github.com/HKUDS/DeepTutor/fork) on GitHub. Your fork (`origin`) may only contain `main`, so fetch `dev` from the original repository (`upstream`). Replace `YOUR-USERNAME` and `fix/short-name` with your GitHub username and branch name.

```bash
# 1. Clone your fork and add the original repository
git clone https://github.com/YOUR-USERNAME/DeepTutor.git
cd DeepTutor
git remote add upstream https://github.com/HKUDS/DeepTutor.git

# 2. Create your branch from upstream/dev
git fetch upstream dev
git switch --no-track -c fix/short-name upstream/dev

# 3. Install in editable mode with everything
python -m pip install -r requirements/full.txt
python -m pip install -e . --no-deps
python scripts/install_extras.py dev
(cd web && npm ci)

# 4. Wire up pre-commit (once per machine)
pip install pre-commit
pre-commit install

# 5. Make your changes, then validate locally
pre-commit run --all-files
```

After committing your changes, push to your fork with `git push -u origin fix/short-name`. Open a PR against `dev` and include your test results.

Browse [`good first issue`](https://github.com/HKUDS/DeepTutor/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) labels for an entry point. Comment on the issue first so others know you're on it.

## Coding standards

We enforce these in CI; running `pre-commit run --all-files` catches the common ones locally.

| Area | Rule |
|------|------|
| Python | Type hints on all signatures; PEP 8 (Ruff); f-strings; small focused functions |
| Docstrings | Google-style for new modules, classes, and public functions |
| Secrets | Never commit; `detect-secrets` runs on every PR |
| Subprocesses | Always `shell=False` |
| Paths | `pathlib.Path` over string concatenation |

Tooling under the hood: **Ruff** (lint + format), **Prettier** (frontend / config), **detect-secrets**, **pip-audit**, **Bandit**, **MyPy**, **Interrogate**.

## Commit messages

```
<type>: <short description>

[optional body]
```

| Type | When |
|------|------|
| `feat` | New feature |
| `fix` | Bug fix |
| `docs` | Documentation only |
| `style` | Formatting, no logic |
| `refactor` | Restructuring, no behavior change |
| `test` | Adding or correcting tests |
| `chore` | Build / tooling / deps |

## What gets reviewed

- **Correctness** — does it solve the stated problem and not introduce regressions?
- **Scope** — small focused changes get merged faster than sprawling ones; split when in doubt.
- **Tests** — new behavior needs new coverage; bug fixes need a regression test where reasonable.
- **Docs** — user-facing changes update the relevant page under `docs/pages/<locale>/docs/`. Update the language versions you can write, and list the others in the PR so maintainers can follow up.

## Contributing to the docs and the manual

The docs, the [Cookbook](/manual/), and [EduHub](/eduhub/) all live in this repository. Open a pull request against `dev`. The [Contribute page](/contribute/) has a ready-made prompt that points your coding agent at the [`content-contributor` skill](https://github.com/HKUDS/DeepTutor/blob/dev/.github/skills/content-contributor/SKILL.md).

| What | Where |
|------|-------|
| Docs page | `docs/pages/<locale>/docs/`, e.g. `en` for English or `zh-cn` for Simplified Chinese |
| Cookbook guide | `docs/pages/<locale>/manual/<audience>/` |
| EduHub skill | `eduhub/skills/<github-username>/<skill-name>/` (`SKILL.md` + `eduhub.json`) |

Write a page in one language: the folder you put it in says which. Readers whose language is missing see your version with a note inviting translations. You can be credited at the bottom of the page with a `contributors` entry in the frontmatter. Run `python3 -X utf8 docs/scripts/check_content.py` before you open the PR. CI runs `content-checks` and `site-build` and posts a live preview link on the PR.

## Help

- [Discord](https://discord.gg/eRsjPgMU4t) — fastest place to ask
- [GitHub Discussions](https://github.com/HKUDS/DeepTutor/discussions) — long-form Q&A
- [WeChat community](https://github.com/HKUDS/DeepTutor/issues/78) — Chinese-speaking contributors
- [Issues](https://github.com/HKUDS/DeepTutor/issues) — bug reports and feature requests

## See also

- [`CONTRIBUTING.md`](https://github.com/HKUDS/DeepTutor/blob/main/CONTRIBUTING.md) — full document (branching policy, security practices, maintainer)
