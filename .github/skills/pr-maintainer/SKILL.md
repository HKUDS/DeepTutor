---
name: pr-maintainer
description: >-
  Review pull requests on HKUDS/DeepTutor with strict read-only verification
  and human-in-the-loop confirmation. Reads the actual diff instead of trusting
  the PR description, checks against origin/dev and CI gates, verifies
  technical claims concretely, evaluates code quality against DeepTutor's
  architecture checklist, and outputs an actionable verdict plus Review comment
  drafts for the human Maintainer to approve. Never auto-merges PRs, never
  pushes to contributor branches, never closes PRs without explicit approval,
  and escalates architecture/product decisions via /pancake.
---

# pr-maintainer

Assess pull requests on `HKUDS/DeepTutor` and produce a clear, evidence-backed
review report and comment draft so a human Maintainer can supervise and make the
final call safely.

- Repository: `HKUDS/DeepTutor` (detect local root via `git rev-parse --show-toplevel`).
- Branch model: **`dev` is the only integration branch**; **`main` is release-only** (locked to release owner).

---

## 0. Permission & Safety Guardrails (Hard Rules)

This skill is **read-only by default**. The Agent reads diffs, runs local
checks, and drafts review feedback; the human Maintainer makes every decision
and owns merging.

### Allowed automatically (read-only)
- Inspecting PR metadata, diffs, review history, assignees/claim status, and CI
  runs (`gh pr list`, `gh pr view`, `gh pr diff`, `gh pr checks`, `gh api` GET
  requests).
- Filtering out already-claimed PRs when running in batch mode, and checking out
  a PR into an isolated worktree or detached HEAD to run read-only verification
  (tests, lint, typecheck, minimal repro scripts) without modifying the user's
  working tree.
- Producing a lightweight unclaimed candidate table (for batch runs) or a
  structured review report and exact Review comment drafts.

### Requires explicit human confirmation BEFORE executing
- **Batch claiming (`/claim` / `/unclaim` or `gh pr edit --add-assignee @me --add-label reviewing`)**:
  low-risk and reversible — once the Maintainer selects a batch of PR numbers to
  review (e.g., "claim 1, 3, 4"), the Agent may batch-claim those PRs to lock
  them and prevent collisions with other Maintainers.
- **Every `gh pr review`** (`--comment`, `--request-changes`, `--approve`) or
  **`gh pr comment`** (including `/pancake [reason]`) — must first display the
  PR `#N`, verdict, supporting evidence, and exact comment text, then wait for
  explicit approval (single PR or selective batch like "post 1, 3; skip 2")
  before posting.
- **Approving fork CI (`action_required`)** or **retargeting base branch**
  (`main` → `dev`) — flag it clearly and ask for confirmation before running
  `gh pr edit` or approving workflow runs.

### Strictly prohibited
1. **Never auto-merge (`gh pr merge`).** Even in batch mode, leave the final
   merge decision and merge action to the human Maintainer.
2. **Never push commits to a contributor's branch**, never `git push --force`,
   and never silently rewrite a PR.
3. **Never close a PR automatically** without explicit Maintainer instruction.
4. **Never recommend merging a PR with red/missing required CI**, unresolved
   conflicts, or target branch `main`.
5. **Never run repo-wide formatters** (`ruff format .`) on the local checkout.

---

## 0.5 States: Every Open PR Has Exactly One

GitHub is the source of truth. `.github/workflows/state-sync.yml` sets the state
from the reviews and commits within about an hour, so submit a real GitHub
review (`--approve` / `--request-changes`) instead of a plain comment, and never
edit these labels by hand.

| State | Whose turn | Set when |
| --- | --- | --- |
| `needs-review` | PR team | New PR, or the author pushed after changes were requested (the same reviewer is asked again) |
| `needs-author` | Author | A maintainer requested changes on the current commit |
| `ready-to-merge` | PR team | A maintainer approved and nobody is requesting changes |
| `needs-pancake` | Project lead | `/pancake <question and recommended option>` |

Draft PRs have no state.

### Work order for each run
1. `ready-to-merge`: check CI and conflicts, then hand it to the human to merge.
2. `needs-review` PRs where you or your Maintainer requested the changes:
   re-review these first (§2.7). They are already assigned, so the unclaimed
   filter below hides them.
3. Other unclaimed `needs-review` PRs, oldest first.

---

## 1. Scope, Anti-Collision & Batch Workflow

Accept whatever the Maintainer names: a single PR (`#3214`), a list, `open`, or
a time range (e.g. "last 5 days", `created:>=YYYY-MM-DD`). Default when
unspecified: open, **unclaimed** PRs.

```bash
gh pr list --repo HKUDS/DeepTutor --state open --limit 200 \
  --search "created:>=<YYYY-MM-DD>" \
  --json number,title,author,createdAt,isDraft,baseRefName,mergeable,additions,deletions,changedFiles,labels,assignees,reviewRequests,url
```

- **`--limit` is mandatory.** The `gh` default is 30 and truncates silently.
- **Use today's date from the environment**, never from memory.
- **Distinguish `created:` vs `updated:`** — recently opened PRs use `created:`;
  older PRs that just received new commits need `updated:`. State which you used.
- **Anti-collision filter (batch default)**: skip PRs that already have
  `assignees`, the `reviewing` label, or an active non-author Reviewer (unless
  the Maintainer explicitly asks to include claimed PRs or filter by their own
  assigned PRs). Report the count of skipped claimed PRs so totals add up.
- **Review open PRs; count the rest.** If reviewing a date window, note totals
  for merged/closed PRs so nothing looks silently dropped, and skip already
  merged ones.
- **Group related PRs by theme cluster**, not just by number — contributors
  often open a stacked family of PRs where merge order and shared seams matter.

### Batch 3-Stage Pipeline (when scope has 2+ PRs)

1. **Stage 1 — Scan unclaimed pool → Select & batch-claim**:
   - Output a compact one-line-per-PR table of unclaimed candidates grouped by
     theme cluster (index, `#N`, author, base, Draft/CI, `+add/-del`, files,
     title).
   - Wait for the Maintainer to pick a batch (e.g. "领 1、3、4" or "领前 3 条";
     skip Stage 1 if the Maintainer already passed an explicit list of PRs to
     review directly).
   - Once picked, batch-claim those PRs (`gh pr edit <N> --add-assignee @me --add-label reviewing`
     or post `/claim`) to lock them and prevent duplicate review. (If you drop a
     PR later, release it with `/unclaim`.)
2. **Stage 2 — Batch read-only deep review → Risk-grouped summary**:
   - Review every claimed PR using §2 & §3, then group verdicts into a numbered
     summary table:
     - **A 组（建议合入）**：diff 干净、CI 全绿、测试齐全，等你亲自点合并
     - **B 组（改后合 / 建议打回）**：附具体行级问题与 Review 草稿
     - **C 组（需 `/pancake` 拍板）**：涉及架构、依赖或产品取舍
   - Attach numbered review drafts below the summary table.
3. **Stage 3 — Selective batch confirmation**:
   - Let the Maintainer approve Review comments selectively in one reply (e.g.,
     `"发 2、3 的 Request Changes；4 发 /pancake；1 我自己去 GitHub 点合"`).
   - **Never batch-merge**: merging stays strictly manual by the human Maintainer.

---

## 2. How to Review a PR

**Read the diff, never trust the description.** PR titles and bodies routinely
overstate, mislabel, or bundle unrelated changes.

```bash
gh pr view <n> --repo HKUDS/DeepTutor \
  --json title,author,baseRefName,isDraft,mergeable,statusCheckRollup,additions,deletions,changedFiles,body,reviews,comments
gh pr diff <n> --repo HKUDS/DeepTutor
```

Work through these checks in order:

### 2.1 Is it already obsolete or duplicated on `origin/dev`?
Always `git fetch origin dev` first. Check whether `origin/dev` already solves
the problem (via another PR or a cleaner mechanism) by grepping for the
**behaviour**, not just the PR's string literals.

### 2.2 Does the title match the diff scope?
Compare `changedFiles` and per-file line counts against what the title claims.
A "focused fix" whose actual subject is a small minority of the diff — or that
bundles unsolicited refactors / unrelated features — should be sent back to
split, not rubber-stamped.

Judge the PR by the type its diff shows, using the PR type table in
[`code-contributor`](../code-contributor/SKILL.md) §1, even if the title says
otherwise. Then check:
- **Shared core**: does the diff reach the agent loop, stored data, public APIs
  or the global layout? If so, review that part first. Touching it is not a
  defect; if **Impact** is missing or wrong, point out what it left out.
- **UI**: does it restyle or rearrange anything beyond the stated change? If
  there are no before/after screenshots, ask for them or take them yourself.
  Missing screenshots alone don't block a merge.

### 2.2.1 Does it match its issue?
- Find the linked issue (`Closes #N` / `Related to #N`) and read its brief.
  Check the diff against **In scope** and every **Done when** item, and name the
  ones that are missing.
- A `feat` needs an issue marked `ready`. If there is none, or the direction is
  not settled, don't review the code yet: ask the author to open or link one so
  the issue team can agree on it first. Small, obvious fixes don't need an issue.
- If the PR finishes only part of the issue, it must say `Related to`, not
  `Closes`, because `Closes` closes the issue at the next release.

### 2.3 Base branch & CI status
- If `baseRefName` is `main`: **cannot be merged** as-is; must be retargeted to
  `dev` first (and CI only runs meaningfully against `dev`).
- Empty `statusCheckRollup` on a fork PR usually means CI is waiting in
  `action_required` for first-time contributor approval (and requires re-approval
  after every new push).
- Check whether the PR is still `Draft`.

### 2.4 Verify technical claims cheaply and concretely
Spend review effort verifying high-risk assumptions rather than skimming syntax:
- **Upstream APIs & dependency pins**: verify that every called kwarg/method
  exists in the minimum pinned version in `requirements/` or `pyproject.toml`,
  and that newly pinned versions actually exist on PyPI/npm.
- **Framework & runtime semantics**: e.g., middleware ordering on exceptions,
  default-argument evaluation at import time, async locking / event-loop
  blocking, Windows vs POSIX path/encoding/symlink portability.
- **Security & data safety**: untrusted input, path traversal, secret leakage,
  destructive writes or read-modify-write corruption.

### 2.5 Hold your own review claims to the same bar
Every sentence in your review that describes existing code **must trace to a
file you actually opened (`path:line`)**. Comparative claims ("unlike other
capabilities…") require checking the other implementations. Unsourced claims
mislead both the Maintainer and the contributor.

### 2.6 Run checks that CI may skip (when checking out locally)
- **Python**: `ruff check` + `ruff format --check` on the PR's changed files,
  plus targeted `pytest` covering the touched modules.
- **Web (`web/`)**: `npm run check:fast` (runs `contracts:check`,
  `architecture:check`, `typecheck`, `test:node`, `test:unit`, `lint`, and
  `i18n:check`).
- **False-red sanity check**: if a local test fails for missing runtime config
  (`data/user/settings/*.json` or `tests/fixtures/`), verify on the base commit
  in the same worktree before blaming the PR.

### 2.7 Re-review after changes
- Read your earlier review and the commits since then:
  `gh api repos/HKUDS/DeepTutor/compare/<reviewed-sha>...<head-sha>`.
- Go through each requested change and mark it done, not done or answered.
- Only raise new points for problems introduced by the new commits, or for
  blocking ones missed before. Say so when you missed it.
- End with a real review: approve, or request the remaining changes.

---

## 3. Code Quality Review Checklist (Read-Only Evaluation)

Evaluate the diff against DeepTutor's standing engineering bar:
**decoupled, clear, stable, no redundancy.**

### EduHub and Projects submissions

Require an English `summary` in each submitted catalog card. Compare it with
the actual skill or repository and any supplied translations. Verify that
the page shows its own language when available and otherwise English.
Flag missing or misleading English descriptions before recommending merge,
even when automated language detection is inconclusive. This requirement
does not apply to the skill instructions, Docs or Cookbook pages.

### Decoupled
- **Single source of truth**: does the PR converge on one seam/helper instead of
  copy-pasting the same guard or branch across multiple call sites?
- **Read paths must not write**: query/inspect paths should never implicitly
  create state or mutate files.
- **Clean layer boundaries**: cross-layer strings/events belong as named
  constants beside the protocol/interface, not magic strings buried in consumers.

### Clear
- **No silent discards or swallowed errors**: every `except`, `continue`, or
  skip branch should either surface actionable context to the caller/user or
  explicitly justify why silence is safe.
- **No misleading code**: dead locks, unused flags, or comments that contradict
  actual invariants are defects.
- **UI copy vs. wire protocol**: user-facing strings belong in
  `web/locales/*/app.json` via `t()` (keeping locales consistent); wire/protocol
  tokens stay literal and must never be translated.

### Stable
- **No new data-loss or regression path**: lenient parsing on reads is fine,
  never silently corrupt data on read-modify-write paths.
- **Backward compatibility**: new optional fields/flags should preserve existing
  default behaviour and pin it with a test.
- **Tests where the bug lived**: verify the PR includes a regression test that
  would actually fail without the fix (not a tautological mock).
- **Desktop release check** (if touching `apps/desktop/` or release workflows):
  ensure macOS Apple Silicon, macOS Intel (`x64`), and Windows targets remain
  intact.

### No redundancy
- Does the PR duplicate an existing utility, abstraction, or already-landed fix
  on `origin/dev`?
- Does it keep the diff minimal and local, without drive-by formatting or
  unneeded abstractions?
- In a `feat`, does every new file, option and fallback serve the stated need?
  Name the ones to remove.
- Ask only for fixes to problems that can really happen in this change. Put the
  rest under Residual so the PR doesn't keep growing.

---

## 4. Classification & Escalation

Assign one of **4 actionable verdicts**:

| Verdict | Meaning | Next step (after human confirms) |
| --- | --- | --- |
| **建议合入** | Diff is clean, scoped, tested, targets `dev`, CI green, no blocking doubts | Human Maintainer approves / merges on GitHub |
| **改后合** | Good direction, needs concrete fixes first | Post `Request Changes` with **exact, actionable fixes** ("needs work" is not a verdict) |
| **建议打回 / 关闭** | Already done on `dev`, obsolete, title ≠ diff, or net-negative | Post the reason, link what replaces it, and say what would make it worth reopening; human decides whether to close |
| **需核心团队拍板（`/pancake`）** | Product direction, architecture reversal, public API/dependency change, core state-machine rewrite, or scope question | Summarize trade-offs cleanly and post `/pancake <brief>` — do **not** launder a product call into a fake technical objection |

Notes:
- **Retargeting (`main` → `dev`) and rebasing are prerequisites**, not verdicts.
- **Always state the Residual** — non-blocking limitations or follow-ups the
  Maintainer should know before merging (e.g., "not verified on physical Intel
  Mac", "existing flattened KBs need a manual re-sync").
- **Feishu & Bitable auto-sync**: once the Maintainer submits `Request Changes`
  or merges the PR on GitHub, the team relay automatically updates the `#M`
  ticket, notifies the contributor, and syncs the Feishu Bitable within ~2
  minutes (no duplicate manual status updates needed).

---

## 5. Output Format for Human Supervision

Present the review concisely in **Chinese** (while matching the PR's language in
the GitHub Review draft) so the Maintainer can verify and act quickly.

For **batch runs (2+ PRs)**, always start with a numbered risk-grouped summary
table (`序号 | 分组 | #N | 作者 | CI/冲突 | 判定 | 建议动作`), followed by each
PR's detail block:

```markdown
### [1] PR #<N>：<标题>（by @<author> → `<base>`）
- **判定**：建议合入 / 改后合 / 建议打回 / 需核心团队拍板（`/pancake`）
- **CI 与冲突**：<CI 状态 + 是否 mergeable + 是否需 retarget/rebase>
- **改动核实**：<基于真实 diff 的 2–3 句摘要，标出关键 `file:line`>
- **发现的问题 / 风险**：
  1. [阻断/建议] `path/to/file:line` — 具体问题与建议改法
- **残留说明（Residual）**：<合入后仍需注意的边界或后续项，无则写无>
- **待确认操作与评论草稿**（不会自动执行，等你确认）：
  - 建议动作：`gh pr review <N> --request-changes`（或 `--comment` / 由你亲自合入 / `/pancake ...`）
  - 评论草稿：
    > <清晰、尊重贡献者的具体评审意见>
```

Stop after presenting the report and drafts. Wait for the Maintainer's explicit
confirmation (single item or selective batch like `"发 2、3，跳过 4"`) before
posting any review or comment, and always leave merging to the human Maintainer.
