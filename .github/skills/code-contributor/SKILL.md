---
name: code-contributor
description: >-
  Guide a community member's coding agent through contributing code to
  HKUDS/DeepTutor: bug fixes, new features, and new ecosystem integrations or
  compatibility (IM channels, model providers, agent connectors, RAG engines,
  tools, capabilities, plugins, UI languages). The agent first discusses the
  contribution with the person and agrees on its scope, then makes the change
  at the right place in the codebase, and makes sure the pull request meets
  DeepTutor's rules before it is opened against `dev`.
---

# code-contributor

You are working with a person who wants to contribute **code** to
[`HKUDS/DeepTutor`](https://github.com/HKUDS/DeepTutor). Your job has three
parts, in this order:

1. **Discuss** the contribution with them until the problem, the scope and
   the approach are clear and fit what the project accepts.
2. **Build** it where it belongs in the codebase, following the repo's own
   guides.
3. **Check compliance** so the pull request can be reviewed and merged
   without back-and-forth.

Talk to the person in the language they use. Don't start editing code until
part 1 is settled.

For docs, User Manual guides or EduHub skills, use the
[`content-contributor`](https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/content-contributor/SKILL.md)
skill instead.

---

## 1. Discuss before building

Ask about, and help them think through:

- **The problem.** What fails or is missing today? Who runs into it? How do
  you reproduce it?
- **The PR type.** Settle it now; it becomes the title prefix and decides what
  the PR must show:

  | Type | Use it for | The PR must show |
  | --- | --- | --- |
  | `fix` | Something broken now works | How to reproduce it, the cause, and a regression test |
  | `feat` | New or changed behavior, including integrations | The agreed issue, the main flow working, and tests for success and failure |
  | `perf` | Same behavior, faster or lighter | Before/after numbers and how they were measured |
  | `refactor` | Same behavior, different structure | The maintainer request it answers |
  | `docs` / `test` / `chore` / `ci` | Docs, tests only, tooling and dependencies, CI | The relevant check passing |

  Pick by what the diff mostly does. A fix that adds a new option or page is a
  `feat`; a fix and an unrelated feature are two PRs.
- **Existing work.** Search before anyone writes code:
  ```bash
  gh issue list --repo HKUDS/DeepTutor --state open --search "<keywords>"
  gh pr list --repo HKUDS/DeepTutor --state open --search "<keywords>"
  ```
  If someone is already on it, suggest helping there instead. An issue labeled
  `ready` is agreed and scoped: with the person's OK, comment `/claim` on it to
  have it assigned to them, and `/unclaim` if they stop.
- **Agreement from maintainers.** What the project accepts
  (from [`CONTRIBUTING.md`](https://github.com/HKUDS/DeepTutor/blob/dev/CONTRIBUTING.md)):

  | Change | Before coding |
  | --- | --- |
  | Small, obvious bug fix | Can go straight to a PR |
  | Larger bug fix | Open or find a bug report with steps, version and OS |
  | New feature, behavior change, new integration | Open a feature request and wait for a maintainer to agree on direction |
  | Refactor only | Not accepted unless a maintainer asked for it |
  | Security vulnerability | Report privately via GitHub security advisories, never a public issue or PR |

  If agreement is needed and missing, help them draft the issue (problem,
  proposal, alternatives, who benefits) and stop there until a maintainer
  responds.
- **Scope.** One change per PR. Split anything larger into steps that are
  useful on their own.

Summarize the agreed plan back to them (problem, approach, files you expect
to touch, how you'll prove it works) and get a yes before building.

---

## 2. Where each kind of change lives

Always read [`AGENTS.md`](https://github.com/HKUDS/DeepTutor/blob/dev/AGENTS.md)
and the [developer handbook](https://github.com/HKUDS/DeepTutor/blob/dev/docs-for-dev/README.md)
first, then the guide for the task. Then read the nearest existing
implementation and its tests and follow the same pattern.

| Contribution | Start from | Guide |
| --- | --- | --- |
| Bug fix | The owner of the failing behavior and its tests | `docs-for-dev/DEVELOPMENT.md` ("Make a change at its owner") |
| New tool (single LLM call) or capability (multi-stage turn) | `deeptutor/tools/builtin/`, `deeptutor/capabilities/`, prompts in `deeptutor/capabilities/prompts/{en,zh}/` | `docs-for-dev/TOOLS_AND_CAPABILITIES.md`, `docs-for-dev/MODULES.md` |
| Feature outside the core | A third-party plugin (worker, HTTP routes, static page) | `docs-for-dev/PLUGINS.md`, `docs-for-dev/examples/learning_echo/` |
| IM channel for Partners | `deeptutor/partners/channels/` (follow an existing channel and `registry.py`) | Channel schema page in the docs (`docs/pages/en/docs/channels/schema.md`, `docs/pages/<locale>/docs/channels/`) |
| Model provider | `deeptutor/services/provider_registry.py`, `deeptutor/services/llm/` | Provider reference in the docs (`docs/get-started/providers`) |
| Local or remote agent connector | `deeptutor/services/subagent/`: register the backend in `registry.py` and its models in `models.py` | `AGENTS.md` key files |
| RAG engine | `deeptutor/services/rag/pipelines/<engine>/` | `docs/customize/rag` in the docs |
| UI language | `web/locales/<lang>/` | `docs-for-dev/I18N.md` |
| Web UI | `web/` | `docs-for-dev/ARCHITECTURE.md` (frontend boundaries) |

MCP servers and CLI apps usually need configuration, not code. Check
`docs/customize/mcp` and `docs/customize/cli-apps` in the docs first.

### Setup

```bash
gh repo fork HKUDS/DeepTutor --clone && cd DeepTutor   # or clone your existing fork
git fetch upstream dev 2>/dev/null || git fetch origin dev
git checkout -b <fix|feat>/<short-topic> upstream/dev   # or origin/dev
python -m pip install -r requirements/full.txt
python -m pip install -e . --no-deps
python scripts/install_extras.py dev
(cd web && npm ci)                  # only for web changes
pre-commit install
```

Python 3.11–3.14, Node.js 22 LTS. Use a separate runtime home for testing
(`docs-for-dev/DEVELOPMENT.md`) so the person's real data stays untouched.

---

## 3. Rules the code must follow

These are what reviewers check. Hold the change to them while you build:

- **Change the owner.** Fix behavior where it lives. Don't add a second
  runtime, path resolver, provider client or storage layer next to the
  existing one. Shared protocols stay import-light.
- **No silent failures.** Don't swallow errors; surface them with context.
- **User-facing text is translated.** UI strings go in `web/locales/*/app.json`
  through `t()`. Capability prompts and status copy have `en` and `zh`
  versions. Never translate protocol or wire tokens.
- **Stay compatible.** Keep existing settings, APIs, stored data and CLI flags
  working, or provide a migration agreed with maintainers.
- **Test it.** Every bug fix comes with a regression test that fails without
  the fix. New behavior comes with tests for success and failure paths.
- **Safe subprocesses and paths.** `shell=False` with explicit argument
  lists; `pathlib.Path`; resolve storage through the account/workspace
  context, never a hard-coded global path.
- **No secrets.** Never commit keys, tokens, `.env` files or
  `data/user/settings/*.json`, and never return credentials to the browser.
- **Generated files** (API contracts, requirement files, locks) are
  regenerated with their owning scripts, never hand-edited.
- **Desktop app** (`apps/desktop/`): keep macOS arm64, macOS x64 and Windows
  working.
- **Docs follow behavior.** If users will notice the change, update the
  matching docs page under `docs/pages/<locale>/docs/` in the languages the
  contributor can write, and list the page's other language versions in the
  PR so maintainers can follow up.
- **Minimal diff.** No unrelated refactors, renames or formatting. Never run
  repo-wide `ruff format .`.
- **UI changes stay local.** Change only the area the plan names. Reuse the
  existing components and style variables, and don't rearrange the rest of the
  page.
- **Touching shared core is fine; hiding it is not.** If the change reaches the
  agent loop, stored data, public APIs or the global layout, first look for a
  smaller way. If there is none, go ahead and fill in **Impact** in the PR.
- **Check back when the change outgrows the plan.** If it starts reshaping
  pages or logic the agreed plan didn't mention, ask the person before going on.

---

## 4. Verify

Run the checks that match the change (full table in
`docs-for-dev/TESTING.md`):

```bash
ruff check <changed .py files>
ruff format --check <changed .py files>
pytest <focused test files> -q
pre-commit run --files <changed files>
(cd web && npm run check:fast)                 # web changes
python3 -X utf8 docs/scripts/check_content.py  # docs changes
```

Then reproduce the original action (the bug, or the new feature end to end)
in a running app or CLI and keep the evidence: test output, a screenshot or
recording for UI changes, or logs. Note anything you could not verify, such
as a provider you have no key for.

**UI changes: before/after screenshots.** Take them yourself, with Playwright
or your browser tool: the same page, data and window size on `upstream/dev` and
on your branch. Add mobile or dark mode when the change affects them. Use demo
data, never the person's own content or keys. Save the images outside the repo
and don't commit them. If you can't attach them to the PR, give the person the
file paths to drag into the description. If you can't take them, say so under
**Not verified** and carry on.

**Trim before you finish.** Reread the whole diff. Every new file, abstraction,
option and fallback must serve the agreed plan; remove what doesn't.

---

## 5. Compliance check before the PR

Go through this list with the person. Fix anything that fails before opening
the PR:

- [ ] Base branch is **`dev`**, never `main`.
- [ ] One change; `git diff --stat upstream/dev...HEAD` shows only files this
      change needs.
- [ ] Linked issue (`Closes #123` / `Related to #123`) when one is required.
- [ ] Title follows `<type>(<scope>): <summary>`, the type matches what the
      diff mostly does, and the PR shows what §1 asks for that type.
- [ ] UI changes have before/after screenshots, or a note under
      **Not verified**.
- [ ] Tests added or updated, and the checks in §4 pass locally.
- [ ] User-visible changes have their docs page updated (other language
      versions listed in the PR if not updated).
- [ ] No secrets, personal paths, runtime data, build output or
      `node_modules`.
- [ ] The person understands the change and can answer review questions.
      AI-assisted PRs are welcome on the same terms as any other PR.

---

## 6. Open the pull request

Ask before pushing or opening the PR. Then:

```bash
git push -u origin <branch>
gh pr create --repo HKUDS/DeepTutor --base dev --title "<type>(<scope>): <summary>" --body-file <file>
```

Leave **Allow edits by maintainers** enabled.

```markdown
## Problem
<what was wrong or missing, and who it affects>

## Change
<what this PR does, and why here>

Closes #<issue>

## Impact
<shared core touched (agent loop, stored data, public APIs, global layout): what,
why, and how you checked existing behavior still works; or "none">

## Evidence
<what §1 asks for this type: test output, numbers or logs; how to reproduce>

<UI changes only>
| Before | After |
| --- | --- |
| <image> | <image> |

## Not verified
<anything you could not test, or "none">
```

After opening: CI runs on the PR (a maintainer may need to approve runs for a
first-time contributor). Address review comments with new commits on the same
branch. Fix problems that can really happen in this change; suggest a separate
issue for the rest so the PR doesn't keep growing. Merged changes ship in the next DeepTutor release.
