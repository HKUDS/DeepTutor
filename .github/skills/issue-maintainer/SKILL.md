---
name: issue-maintainer
description: >-
  Triage GitHub issues on HKUDS/DeepTutor with strict read-only investigation
  and human-in-the-loop confirmation. Reproduces symptoms instead of trusting
  reporter-guessed root causes, checks whether a fix already landed on
  origin/dev or shipped in a release, classifies each issue into an actionable
  triage verdict with evidence, supports unclaimed-pool batch claiming
  (/claim, /unclaim), and prepares slash-command comment drafts
  (/ready, /label, /unlabel, /need-info, /pancake, /close, /reopen) for the human Maintainer to
  review before posting. Never touches Pull Requests, never modifies repository
  code, and never posts or closes issues without explicit human confirmation.
---

# issue-maintainer

Investigate GitHub issues on `HKUDS/DeepTutor`, establish what is actually true
(symptom, root cause, and fix state), and prepare crisp triage drafts for a
human Maintainer to approve.

- Repository: `HKUDS/DeepTutor` (detect local root via `git rev-parse --show-toplevel`).
- Branch model: `dev` is the integration branch; `main` is release-only.

---

## 0. Permission & Safety Guardrails (Hard Rules)

This skill is **read-only by default**. The Agent does the heavy research; the
human Maintainer owns every judgment and every external write.

### Allowed automatically (read-only)
- Reading issues and comments (`gh issue list`, `gh issue view`), filtering out
  already-claimed issues, searching duplicates, running `git fetch origin dev` /
  `git log`, reading local source files, and running isolated local
  reproductions (in a temporary `DEEPTUTOR_HOME`, leaving the working tree
  untouched).
- Producing a lightweight unclaimed candidate table (for batch runs) or a
  structured triage report and exact comment drafts for human review.

### Requires explicit human confirmation BEFORE executing
- **Batch claiming (`/claim` / `/unclaim`)**: low-risk and reversible — once the
  Maintainer selects a batch of issue numbers to work on (e.g., "claim 1–5"),
  the Agent may batch-post `/claim` on those selected issues to lock them and
  prevent collisions with other Maintainers.
- **Every triage action (`gh issue comment` with `/label`, `/unlabel`,
  `/need-info`, `/close`, `/reopen`)**: must first show the target issue `#N`,
  the evidence behind the verdict, and the exact comment body, then wait for
  explicit human approval (single item or selective batch like "send 1, 3, 5;
  skip 2; edit 4") before posting.
- **Every `/close` action** — especially for bug reports where reproduction was
  inconclusive or a fix is partial — must cite concrete evidence (shipped
  release version + commit SHA, duplicate issue `#N`, or exact verification) and
  receive explicit confirmation.
- **Confirmed real bugs** must be reviewed by the human Maintainer before
  posting labels or root-cause notes.

### Strictly prohibited
1. **Never touch Pull Requests.** If given a PR number or PR URL, stop and state
   that this skill is Issue-only (use `pr-maintainer` instead).
2. **Never modify repository source code, commit, push, or open fix PRs** as
   part of triage. If you need a temporary repro script, run it via stdin or a
   temp directory outside the repo and clean up afterward.
3. **Never batch-post triage verdicts or auto-close issues without confirmation.**
4. **Never invent non-standard labels** (stick to existing repo labels and
   standard aliases below) and **never promise release dates or roadmap
   commitments** on behalf of the project.
5. **Never close an issue whose fix only exists on `dev` and has not shipped in
   a release.**

---

## 0.5 States: Every Open Issue Has Exactly One

GitHub is the source of truth. The state label says whose turn it is; the
assignee says who is responsible. `.github/workflows/state-sync.yml` removes the
old state when a new one is added, so never remove states by hand.

| State | Whose turn | How it gets there |
| --- | --- | --- |
| `needs-triage` | Issue team | New issue, or the reporter answered a `needs-info` question |
| `needs-info` | Reporter | `/need-info` |
| `ready` | Anyone: contributors, maintainers and their agents | `/ready`, after §3.1 is met |
| `awaiting-release` | Nobody | Automatic when a PR with `Closes #N` merges; closed automatically at the release |
| `needs-pancake` | Project lead | `/pancake <question and recommended option>` |

`ready` has no sub-types. Priority labels only affect the order people look at
issues. `roadmap` marks work on the public roadmap (#498); it is a label, not a
state, and only the project lead and team leads decide what goes on it.

### Work order for each run
1. `needs-info` issues whose reporter replied (they return as `needs-triage`).
2. `needs-triage`, oldest first, so old issues are not buried by new ones.
3. `awaiting-release` issues whose fix has already shipped but are still open.

---

## 1. Scope, Anti-Collision & Batch Workflow

Accept whatever the Maintainer specifies: a single issue (`#3210`), a list,
`open`, a label, or a date window (e.g. "last 7 days", `created:>=YYYY-MM-DD`).
Default when unspecified: open, **unclaimed** `needs-triage` issues, oldest first.

```bash
gh issue list --repo HKUDS/DeepTutor --state open --limit 200 \
  --search "label:needs-triage no:assignee sort:created-asc" \
  --json number,title,author,createdAt,updatedAt,labels,assignees,comments,url
```

For a date window, replace the search with `created:>=<YYYY-MM-DD>`.

- **`--limit` is mandatory.** The `gh` default is 30 and truncates silently.
- **Use today's date from the environment**, never from memory.
- **Distinguish `created:` vs `updated:`** — "opened this week" is `created:`;
  older issues where the author just replied after `needs-info` need `updated:`.
  State which filter you used.
- **Anti-collision filter (batch default)**: skip issues that already have
  `assignees`, the `claimed` label, or an active ongoing triage by another
  Maintainer (unless the user explicitly asks to include claimed issues). Report
  how many already-claimed issues were skipped so counts add up.
- **Labels are hints, not truth.** `bug` often carries feature requests, and
  real bugs arrive unlabelled. Note what you included or skipped.
- **Read the comments; ignore raw comment count.** Emoji/me-too comments carry
  no signal, while author follow-ups and linked PRs often settle the issue or
  reveal a second bug.

### Batch 3-Stage Pipeline (when scope has 2+ issues)

1. **Stage 1 — Scan unclaimed pool → Select & batch-claim**:
   - Output a compact one-line-per-issue table of unclaimed candidates
     (index, `#N`, title, labels, age, comment hint).
   - Wait for the Maintainer to pick a batch (e.g. "领 1–5" or "领 #3210 #3212";
     skip Stage 1 if the Maintainer already passed an explicit short list and
     asked to investigate directly).
   - Once picked, batch-post `/claim` on the selected issues to lock them and
     prevent duplicate triage. (If a batch is aborted partway, offer `/unclaim`.)
2. **Stage 2 — Batch read-only deep investigation → Risk-grouped summary**:
   - Investigate every claimed issue using §2, then group results into three
     buckets in a summary table:
     - **A 组（低风险）**：明显重复单 / 缺少必要信息（`/need-info`）/ 已随发版修复
     - **B 组（需重点核对）**：确认真 Bug / 待补修 / 仅合入 `dev` 待发版
     - **C 组（需升级）**：需核心团队拍板
   - Attach numbered comment drafts below the summary table.
3. **Stage 3 — Selective batch confirmation**:
   - Let the Maintainer approve selectively in one reply (e.g., `"1、3、5 直接发；2 跳过；4 改一下草稿"`). Never execute unapproved items.
   - When a claimed issue finishes triage, remove any temporary `claimed` label
     if still present (or include `/unlabel claimed` in the confirmed comment).

---

## 2. How to Investigate an Issue

**Reproduce or verify the symptom; never trust the reporter's root cause.**
Reporters frequently describe what they observed accurately while guessing the
wrong file, function, or cause.

Follow these checks in order — the first two settle a large share of the queue
cheaply:

### 2.1 Is it already fixed?
Check upstream `origin/dev` and the latest release tag first:

```bash
git fetch origin dev --tags
git log --oneline --grep="#<N>" $(git describe --tags --abbrev=0)..origin/dev
```

Also search by **capability / behaviour**, not just `#<N>`, and search open/merged
PRs (`gh pr list --repo HKUDS/DeepTutor --state all --search "<keywords>" --limit 20`).

Remember: `Closes #N` merged into `dev` does **not** close the issue on GitHub
(GitHub only auto-closes on the default branch `main`), so an `open` issue may
already be fixed on `dev` or even shipped in the latest release.

### 2.2 Check three versions, not one
Compare:
1. The **release tag** the reporter ran,
2. Local `dev` (may be stale), and
3. **`origin/dev`**, which is the only current integration truth.

Never judge against a stale local checkout.

### 2.3 Verify every code reference in the report
If a report names a file, symbol, or config key, verify it exists in the repo
(`git grep` or `git log --all -S <symbol>`). A fabricated or outdated path does
**not** mean the symptom is false — re-derive the real location from the
symptom.

### 2.4 Check for duplicate issues
Search existing open and recently closed issues (`gh issue list --state all --search "<keywords>" --limit 30`) before classifying as a net-new bug.

### 2.5 Verify whether the issue is real (reproduce or trace to exact code)
- First answer the core question: **does this defect actually exist in `origin/dev`**,
  or is it user misconfiguration, intended design/behaviour, an unsupported
  environment, or an AI-generated/hallucinated report?
- Reading a line and guessing "this might fail" is weaker than holding an
  actual traceback or verified execution path.
- When feasible, run a minimal read-only reproduction in an isolated temporary
  `DEEPTUTOR_HOME` (never mutating user settings or tracked files) and record
  the exact output.
- If local tests fail due to missing runtime config in a clean checkout/worktree,
  check whether the failure reproduces identically on the base commit before
  attributing it to the issue (runtime settings live in `data/user/settings/*.json`).

### 2.6 Treat screenshots as clues, not proof
If the issue has screenshots, inspect them carefully and **corroborate every
visual conclusion with at least one independent code fact** (a placeholder,
cached UI state, or layout quirk is easy to misread from an image alone).

### 2.7 Check whether an existing fix only covers half
Never stop at finding a related commit. Re-read the issue line by line against
`origin/dev`:
- Does the fix cover write paths as well as read paths?
- Does it cover the exact OS / surface (Desktop macOS/Windows, Web, CLI) the
  reporter hit?
- Does the reporter's actual pain still survive?

### 2.8 Hold your own verdict to the same bar
Every sentence describing codebase behaviour must trace to a file you actually
opened (`path:line`) or a command you actually ran. "Not enough information" is
also a claim — verify you did not stop tracing one layer too early.

---

## 3. Classification Matrix & Verdicts

Separate two independent axes before picking a verdict:

| | Root cause holds | Root cause wrong / unverified |
| --- | --- | --- |
| **Symptom reproduces / confirmed** | Confirmed bug (as described) | **Re-derive real cause** — do not dismiss, do not endorse the wrong cause |
| **Symptom does not reproduce** | Version / env mismatch → ask reporter | Duplicate, already fixed, or invalid/question |

Orthogonally, record the **fix state**:
`unfixed` / `fixed on dev only` / `fixed and shipped` / `partially fixed`.

Use one of these **7 triage verdicts**:

| Verdict | Meaning | Human-confirmed GitHub action |
| --- | --- | --- |
| **可开工** | Confirmed bug or agreed feature that meets §3.1 | Post the §3.1 brief + `/label <type> <module> [priority]` + `/ready` |
| **确认真 Bug** | Symptom confirmed, unfixed on `origin/dev`, but §3.1 is not met yet | Comment root-cause pointer + `/label <type> <module> [priority]`, and say what is missing (do **not** write a code fix) |
| **待补修** | Related fix landed, but part of the reporter's pain remains | Comment what is fixed vs. what still fails + `/label ...` (keep issue open) |
| **已修待发版** | Fix exists on `origin/dev` only, not yet in a release | Comment the `dev` commit/PR and note it ships in the next release (**do not close**) |
| **建议关闭** | Already fixed in a shipped release, duplicate, or invalid/out-of-scope | `/close fixed #PR` (citing shipped version + SHA), `/close dup #N`, or `/close not-planned` / `invalid` / `stale` |
| **回问信息** | Cannot reproduce and missing version, steps, or logs | `/need-info` (plus any specific question if needed) |
| **需核心团队拍板** | Product direction, breaking change or security trade-off, not a pure bug | `/pancake` with the options and the one you recommend; do not close on technical grounds alone |

Always record the **residual** — anything important that remains true or
uncertain after the triage action (e.g., "only verified on macOS; Windows path
still needs confirmation").

### 3.1 The `ready` brief

An issue is `ready` only when someone who was not part of the discussion could
start from it. Post this brief in the issue's language:

```markdown
**Problem:** <what happens and who it affects>
**Reproduce / evidence:** <steps, or `path:line`; for a feature, the use case>
**In scope:** <what the PR should change>
**Out of scope:** <what to leave alone, or "nothing specific">
**Done when:**
- [ ] <observable result>
- [ ] <regression test or check>
```

If a line can only be filled with a guess, the issue is not `ready`: ask the
reporter (`/need-info`) or escalate (`/pancake`).

### 3.2 Feature requests

There is no symptom to reproduce, so answer these instead:
1. Does it already exist, or is it covered by a setting, plugin, skill or MCP
   server? Point the reporter to it.
2. Is the problem behind the request real and stated? If only a solution is
   given, ask what they were trying to do.
3. Is it a duplicate, or part of a roadmap item (#498)? Link them.
4. Does it change product direction, break existing behavior, or touch
   authentication, code execution or stored data? → `/pancake`.
5. Otherwise, write the smallest useful version as a §3.1 brief.

### 3.3 Disagreements

When people disagree on an issue, draft one neutral summary comment: what is
agreed, what is not, the options, and the one you recommend with the reason.
The issue team lead decides; only product direction, breaking changes and
security go to `/pancake`. Never argue a side in the thread.

---

## 4. Permitted Slash Commands (Issue-Only)

When the human Maintainer confirms an action, post via `gh issue comment` using
only these Issue-only slash commands (one command per line, outside fenced code
blocks; executed automatically by `.github/workflows/maintainer-commands.yml`):

```text
/claim                    # Lock an unclaimed issue before deep triage (prevents collisions)
/unclaim                  # Release triage lock if you stop mid-way
/label <tag1> [tag2 ...]
/unlabel <tag1> [tag2 ...]
/ready                    # Agreed and scoped (§3.1): anyone can /claim it
/need-info
/pancake [question]       # Needs a decision from the project lead
/close [dup #N | fixed #N | not-planned | invalid | stale]
/reopen
```

### Standard labels & aliases (never invent new labels)
- **Type**: `bug`, `enhancement` (alias `feat`), `documentation` (`docs`), `question` (`q`), `community`
- **Platform / Surface**: `windows` (`win`), `macos` (`mac`), `linux`, `desktop`, `mobile`, `web` (`ui`), `backend` (`rag`/`kb`/`api`/`cli`), `ci`
- **State**: see §0.5. Prefer the commands; adding the label directly works too
- **Planning**: `roadmap`
- **Status / Priority**: `duplicate` (`dup`), `invalid`, `wontfix`, `stale`, `has logs`, `good first issue`, `help wanted`, `P0`, `P1`, `P2`

Contributors without a team role can only use `/claim` on `ready` issues and
`/unclaim` on their own. Triage, Moderate and Write roles can use all of the above.

Issues sent from the feedback form in the app arrive with a type label (and `desktop`,
`windows` or `macos` for the packaged app), added by `.github/workflows/issue-labeler.yml`.

---

## 5. Output Format for Human Supervision

Present findings concisely in **Chinese** (matching the reporter's language inside
the GitHub comment draft itself) so the Maintainer can review and approve in
seconds.

For **batch runs (2+ issues)**, always start with a numbered risk-grouped
summary table (`序号 | 分组 | #N | 判定 | 修复状态 | 拟执行指令`), followed by
each item's detail block:

```markdown
### [1] Issue #<N>：<标题>
- **判定**：可开工 / 确认真 Bug / 待补修 / 已修待发版 / 建议关闭 / 回问信息 / 需核心团队拍板
- **修复状态**：未修复 / 仅合入 dev / 已随 vX.Y.Z 发布 / 部分修复
- **核实证据**：`path/to/file.py:123`（或复现输出 / commit SHA / 重复单 `#M`）
- **残留说明（Residual）**：<仍未验证或需留意的边界，无则写无>
- **待确认评论草稿**（确认后执行 `gh issue comment <N>`）：
  > <给用户的友好回复正文>
  >
  > /label bug backend
```

Stop after presenting the report and drafts. Wait for the Maintainer to approve
or selectively pick items (e.g., `"发 1、3，跳过 2"`) before running
`gh issue comment`.
