---
name: team-contributor
description: >-
  Guide members of the DeepTutor Feishu open-source team from task claiming to
  merged PR, and generate exact, ready-to-copy Feishu bot commands for
  Open-Source Manager (/tasks, /claim-task, [Txx], [Txx] UPDATE, [PR], [CI],
  [Issue], /m, /cancel). Delegates coding standards and verification to
  code-contributor, and Docs/Cookbook/EduHub authoring to content-contributor.
  Never requires Feishu CLI or credentials and never sends Feishu messages
  itself — the human contributor copies and sends the final Feishu message.
---

# team-contributor

Help members of the DeepTutor Feishu open-source team coordinate smoothly with
the **`Open-Source Manager`** Feishu bot and the team task board — without
needing Feishu CLI, tokens, or memorizing command syntax.

- Repository: `HKUDS/DeepTutor` (detect local root via `git rev-parse --show-toplevel`).
- Branch model: **`dev` is the only integration branch**; **`main` is release-only** (never target `main` in a PR).
- Team task board (Feishu Bitable): https://ecn8ggxk4baq.feishu.cn/base/Y0d3b3qp6adtpAsNANCcOpbPn0f
- Companion skills (read from `.github/skills/` locally, or via GitHub raw URL):
  - **Code changes** (bug fixes, features, integrations) → [`code-contributor`](https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/code-contributor/SKILL.md)
  - **Content changes** (Docs, Cookbook, EduHub skills) → [`content-contributor`](https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/.github/skills/content-contributor/SKILL.md)

---

## 0. Role & Safety Guardrails (Hard Rules)

The Agent handles task/PR state inspection, delegates implementation and local
compliance checks to `code-contributor` or `content-contributor`, and drafts
**exact copy-paste Feishu messages**. The human contributor always owns sending
messages in Feishu and confirming remote GitHub actions.

### Allowed automatically
- Reading repo files, `.github/skills/`, `AGENTS.md`, `docs-for-dev/`, git status/diff/log,
  and GitHub issues/PRs (`gh issue list`, `gh pr view`, `gh pr checks`, `gh pr diff`).
- Running local tests, typechecks, content checks, and targeted lint checks on touched files.
- Translating the contributor's intent into **exact, ready-to-copy Feishu bot
  commands** and short Bitable progress notes.

### Requires explicit human confirmation BEFORE executing
- Pushing commits (`git push`) or creating/editing GitHub PRs and comments
  (`gh pr create`, `gh pr edit`, `gh pr comment`, `gh issue comment`).
- Any destructive git operation (`git reset --hard`, `git push --force`,
  rebasing shared branches).

### Strictly prohibited
1. **Never send Feishu messages directly and never ask the contributor to set up
   `lark-cli` or Feishu API credentials.** External community members cannot
   OAuth into the team's self-built Feishu app; always hand them the exact
   message to copy and send in Feishu.
2. **Never open a PR targeting `main`** (always target `dev`, or an explicitly
   announced team feature branch when instructed).
3. **Never fabricate PR/Issue URLs, ticket IDs (`#M<N>`), or CI status.** Verify
   with `gh pr view` / `gh pr checks` before writing a handoff message.
4. **Never commit runtime settings (`data/user/settings/*.json`) or `.env` secrets.**

---

## 1. Intent Router — Translate Intent into Feishu Bot Commands

Whenever the contributor explains what they want to do with the team, map their
intent to the right **`Open-Source Manager`** command below.

All commands below work **in DM with `Open-Source Manager` OR in any DeepTutor
team Feishu group** — **no `@Open-Source Manager` needed** (plain non-command
messages still need DM or `@Open-Source Manager`).

| Contributor intent | Command format | Concrete example | What the bot does automatically |
| --- | --- | --- | --- |
| **See open / available tasks** | `/tasks` | `/tasks` | Lists open/available official tasks (`功能性需求` with `Txx` IDs & remaining slots) + active `社区提案` + Bitable URL |
| **Claim an official task** | `/claim-task T<NN>` | `/claim-task T09` | Adds contributor to Bitable `认领人`, fills `认领日期`, sets `进行中`, and **auto-adds them to the task sub-group** (if one exists) |
| **Submit final PR for an official task** (closes the task when merged) | `[T<NN>] <PR URL> <summary>` | `[T05] https://github.com/HKUDS/DeepTutor/pull/123 补完移动端登录页` | Creates `#M<N>` review ticket for Maintainers; on merge, Bitable status flips to **`已完成`** |
| **Submit staged / partial PR for an official task** (task continues after merge) | `[T<NN>] UPDATE <PR URL> <summary>` | `[T05] UPDATE https://github.com/HKUDS/DeepTutor/pull/124 先合脚手架部分` | Creates `#M<N>` review ticket for Maintainers; on merge, Bitable status stays **`进行中`** |
| **Submit general Bug/Feature/Content PR** (not tied to a `Txx` task) | `[PR] <PR URL> <summary>` | `[PR] https://github.com/HKUDS/DeepTutor/pull/123 修复设置页样式错位` | Creates `#M<N>` ticket in Maintainers queue; notifies contributor on claim, feedback, and merge |
| **Request Fork / first-time CI approval** | `[CI] <PR URL>` | `[CI] https://github.com/HKUDS/DeepTutor/pull/123` | Routes to Maintainers to approve `action_required` GitHub Actions runs |
| **Report or request triage on an Issue** | `[Issue] <Issue URL> <summary>` | `[Issue] https://github.com/HKUDS/DeepTutor/issues/456 Windows 桌面端启动白屏` | Creates `#M<N>` triage ticket in Maintainers queue |
| **Message the assigned reviewer on a ticket** | `/m M<N> <message>` | `/m M56 刚补了单测并解决冲突，麻烦再看下` | Forwards to Maintainers group, **quotes `#M<N>` card and `@`s the assigned reviewer**; reviewer's reply is relayed back |
| **Ask Maintainers a general question** (no ticket ID needed) | `/m <message>` | `/m 请问这个 PR 要不要先 rebase 一下 dev？` | Forwards to Maintainers group without creating a ticket; reviewer's quote-reply is relayed back |
| **Withdraw / cancel a submitted ticket** | `/cancel M<N> [reason]` | `/cancel M56 方案重改，先撤回` | Cancels `#M<N>` and notifies Maintainers |

### Choosing `[T<NN>]` vs `[T<NN>] UPDATE` vs `[PR]` (Avoid the #1 Mistake)
- Ask or verify whether the work belongs to an official Bitable task (`T01`, `T02`, …).
  - If **yes** and merging this PR **completes the entire task** → use **`[T<NN>]`**.
  - If **yes** and this is only **one milestone / sub-PR** (more PRs will follow) → use **`[T<NN>] UPDATE`**.
  - If **no** (standalone bug fix, community proposal, docs/EduHub PR, or ad-hoc enhancement) → use **`[PR]`**.
- If the contributor has multiple stacked PRs, explicitly note merge order in the summary (e.g., `基于 #3064，建议先合 #3064 再合本 PR`).

---

## 2. Team Contribution Lifecycle

Adapt to whichever stage the contributor is currently at — do not force earlier
steps if they already finished coding or already opened a PR.

### 2.1 Pick & Claim Scope
- **Official team task**: have them send `/tasks` in Feishu, pick a task with
  open slots, and send `/claim-task T<NN>` (or inspect the Bitable URL for full
  requirements and linked issues).
- **Standalone GitHub issue**: check open unclaimed issues first to avoid collisions:
  ```bash
  gh issue list --repo HKUDS/DeepTutor --state open --limit 100 \
    --json number,title,labels,assignees,url
  ```
  Skip issues that already have assignees, a `claimed` label, or an active open
  PR (`gh pr list --repo HKUDS/DeepTutor --state open --search "<issue#>"`).
- **New feature or proposal**: add a row in the Bitable `社区提案` table (or open
  a GitHub Issue / send `/m <idea>`) to align direction with Maintainers first.

### 2.2 Build, Verify & Open PR (Delegate to Companion Skills)
Do not maintain separate coding or authoring rules here. Branch from
`origin/dev` (unless an explicit team feature branch was announced) and follow:
- **Code contributions** → read and follow `.github/skills/code-contributor/SKILL.md`
  (architecture locations, coding rules, targeted tests/lint, compliance checklist,
  and PR template).
- **Docs, Cookbook, or EduHub contributions** → read and follow
  `.github/skills/content-contributor/SKILL.md` (single-language rule, frontmatter
  & contributor credit, `check_content.py` / `validate_eduhub.py`, and PR template).

### 2.3 Verify PR Readiness Before Drafting a Feishu Ticket Command
Before outputting a `[T<NN>]`, `[T<NN>] UPDATE`, or `[PR]` command, inspect the
live PR state:
```bash
gh pr view <N> --repo HKUDS/DeepTutor \
  --json number,title,url,baseRefName,isDraft,mergeable,statusCheckRollup
```
- If `baseRefName != "dev"` (and not an approved team feature branch): warn the
  contributor to retarget to `dev` first.
- If `mergeable == "CONFLICTING"`: warn to rebase onto `origin/dev` first.
- If `isDraft == true`: ask whether to mark it Ready for Review first, or
  intentionally submit as Draft.
- If fork CI is waiting in `action_required` / no checks started: also provide
  a `[CI] <PR URL>` copy-paste message so Maintainers can approve CI.

### 2.4 Review Feedback & Auto-Sync
- Pushing new commits on GitHub automatically flips a `返修中` ticket back to
  `验证中` within ~2 minutes.
- Merging or closing the PR on GitHub automatically closes/cancels `#M<N>` and
  syncs Bitable within ~2 minutes (no manual `/done` or `/cancel` needed).
- To reply to review comments or ping the assigned reviewer after pushing fixes,
  draft `/m M<N> <内容>`.
- When a `社区提案` PR is merged, remind the contributor they can update its
  Bitable row status to **`已完成`**.

---

## 3. Output Format for Feishu Handoff (Always Copy-Paste Ready)

Whenever a contributor needs to interact with `Open-Source Manager`, present the
exact handoff block concisely in **Chinese** (matching the contributor's language
if they write in English):

```markdown
### 飞书发送指引
- **发到哪里**：私聊 `Open-Source Manager` 或发到 DeepTutor 开源团队任意群（均无需 `@` 机器人）
- **直接复制发送**：
```text
<exact command, e.g. [PR] https://github.com/HKUDS/DeepTutor/pull/123 修复 xxx（本地 pytest/ruff 已通过）>
```
- **发完后会发生什么**：<一句话说明，例如：机器人会自动生成 #M 单号并派给 Maintainers 群，接单、反馈和合入都会自动同步你>
- **顺手更新多维表格（可选）**：<若涉及进展同步，给出一句可直接粘贴进表格「进展」栏的简短摘要；无需更新时省略此行>
```

Keep the message inside the `text` code block **clean, factual, and human**
(1–3 lines max: link + what changed + verification / merge-order note). Never
pad it with boilerplate.
