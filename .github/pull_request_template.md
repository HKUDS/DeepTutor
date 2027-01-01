<!--
Thank you for contributing to DeepTutor! 🚀

⚠️ BASE BRANCH: set it to `dev`, not `main`.
GitHub preselects `main` for you and it is almost never right — `main` only
moves at a release. A PR opened against `main` gets retargeted before it can
be reviewed, which costs you a round trip. The selector is just above this box.

TITLE: <type>(<scope>): <summary>, for example `fix(chat): keep draft on reload`.
Pick the type by what the diff mostly does:
  fix       something broken now works
  feat      new or changed behavior, including integrations
  perf      same behavior, faster or lighter
  refactor  same behavior, different structure (only if a maintainer asked)
  docs / test / chore / ci

Guidelines: https://github.com/HKUDS/DeepTutor/blob/dev/CONTRIBUTING.md
Using a coding agent? Point it at .github/skills/code-contributor/SKILL.md
-->

## Problem
<!-- What was wrong or missing, and who does it affect? -->

## Change
<!-- What does this PR do, and why here? -->

<!-- Link the issue so the PR gets its labels and the issue is closed at release:
  Closes #123      this PR finishes the issue
  Related to #123  this PR is one part of it, the issue stays open
A feat needs an issue marked `ready`. Small, obvious fixes can go without one. -->
Closes #

## Impact
<!-- Does it touch shared core: the agent loop, stored data, public APIs or the
global layout? Say what, why, and how you checked existing behavior still
works. Otherwise write "none". -->

## Evidence
<!-- Show that it works:
  fix       how to reproduce it, the cause, and a regression test
  feat      the agreed issue, the main flow working, tests for success and failure
  perf      before/after numbers and how you measured them
  refactor  the maintainer request it answers
  others    the relevant check passing -->

<!-- UI changes: drag screenshots into the table. Otherwise delete it. -->
| Before | After |
| --- | --- |
|  |  |

## Not verified
<!-- Anything you could not test, including screenshots you couldn't take, or "none". -->

## Checklist
- [ ] This PR targets `dev` and contains one change.
- [ ] I ran the checks that fit this change, including `pre-commit`.
- [ ] I updated tests and docs where needed.
- [ ] No secrets or personal data in the code or screenshots.
- [ ] I understand this change and can answer questions about it.
