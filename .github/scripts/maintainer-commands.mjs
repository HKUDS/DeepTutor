#!/usr/bin/env node
/**
 * Slash commands for HKUDS/DeepTutor Issues and Pull Requests.
 *
 * Anyone may /claim a `ready` issue and /unclaim their own. Everything else
 * needs a team role: Write and above (or the allowlist) can use every command,
 * Triage and Moderate can use every issue command plus labels and /pancake on PRs.
 *
 * Supported commands (one per line, outside fenced code blocks):
 *   /claim [--force]          (alias: /take)
 *   /unclaim [@username]      (alias: /unclaimed)
 *   /assign @user1 [@user2]
 *   /label <tag1> [tag2 ...]
 *   /unlabel <tag1> [tag2 ...]
 *   /ready                    (issue only: agreed and scoped, open for anyone)
 *   /need-info                (alias: /needs-info)
 *   /close [dup #N | fixed #N | not-planned | invalid | stale]
 *   /reopen
 *   /ci                       (alias: /ok-to-test, PR only)
 *   /pancake [note]           (alias: /escalate [note])
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  ISSUE_STATES,
  LABEL_DEFINITIONS,
  PR_STATES,
  planStateChange,
  stateSet,
} from "./workflow-states.mjs";

const LABEL_ALIASES = {
  bug: "bug",
  feat: "enhancement",
  feature: "enhancement",
  enhancement: "enhancement",
  doc: "documentation",
  docs: "documentation",
  documentation: "documentation",
  q: "question",
  question: "question",
  dup: "duplicate",
  duplicate: "duplicate",
  roadmap: "roadmap",
  invalid: "invalid",
  wontfix: "wontfix",
  stale: "stale",
  p0: "P0",
  p1: "P1",
  p2: "P2",
  win: "windows",
  windows: "windows",
  mac: "macos",
  macos: "macos",
  linux: "linux",
  mobile: "mobile",
  android: "mobile",
  ios: "mobile",
  desktop: "desktop",
  rag: "backend",
  kb: "backend",
  backend: "backend",
  api: "backend",
  cli: "backend",
  web: "web",
  ui: "web",
  ci: "ci",
};

const LABEL_COLORS = {
  reviewing: "1d76db",
  claimed: "0e8a16",
  P0: "b60205",
  P1: "d93f0b",
  P2: "fbca04",
  windows: "1D76DB",
  macos: "5319E7",
  linux: "cfd3d7",
  mobile: "1D76DB",
  desktop: "0052CC",
  backend: "0E8A16",
  web: "5319E7",
  ci: "FBCA04",
};

export function parseMaintainersYaml(text) {
  const logins = new Set();
  for (const raw of (text || "").split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, "").trim();
    const m = line.match(/^-\s*@?([A-Za-z0-9-]+)\s*$/);
    if (m) logins.add(m[1].toLowerCase());
  }
  return logins;
}

export function resolveLabelName(token) {
  const cleaned = (token || "").trim().replace(/^['"`]|['"`]$/g, "");
  if (!cleaned) return "";
  return LABEL_ALIASES[cleaned.toLowerCase()] || cleaned;
}

export function parseCommands(commentBody) {
  const stripped = (commentBody || "").replace(/```[\s\S]*?```/g, "");
  const commands = [];
  for (const rawLine of stripped.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line.startsWith("/")) continue;
    const m = line.match(/^\/([A-Za-z0-9_-]+)(?:\s+(.*))?$/);
    if (!m) continue;
    const verb = m[1].toLowerCase();
    const rest = (m[2] || "").trim();

    if (verb === "claim" || verb === "take") {
      commands.push({ type: "claim", force: /(?:^|\s)--force(?:\s|$)/i.test(rest) });
    } else if (verb === "unclaim" || verb === "unclaimed") {
      const u = rest.match(/^@?([A-Za-z0-9-]+)$/);
      commands.push({ type: "unclaim", target: u ? u[1] : null });
    } else if (verb === "assign") {
      const users = [...rest.matchAll(/@?([A-Za-z0-9-]+)/g)].map((x) => x[1]);
      if (users.length > 0) commands.push({ type: "assign", users });
    } else if (verb === "label" || verb === "unlabel") {
      const labels = rest
        .split(/[\s,]+/)
        .map(resolveLabelName)
        .filter(Boolean);
      if (labels.length > 0) commands.push({ type: verb, labels });
    } else if (verb === "ready") {
      commands.push({ type: "ready" });
    } else if (verb === "need-info" || verb === "needs-info") {
      commands.push({ type: "need-info" });
    } else if (verb === "close") {
      commands.push({ type: "close", arg: rest });
    } else if (verb === "reopen") {
      commands.push({ type: "reopen" });
    } else if (verb === "ci" || verb === "ok-to-test") {
      commands.push({ type: "ci", rerun: /\brerun\b/i.test(rest) });
    } else if (verb === "pancake" || verb === "escalate") {
      commands.push({ type: "pancake", note: rest });
    }
  }
  return commands;
}

const TRIAGER_PR_COMMANDS = new Set(["label", "unlabel", "pancake"]);

/** Whether someone with `role` may run `cmd`. Roles: maintainer, triager, none. */
export function isAllowed(cmd, { role, isPR, actor }) {
  if (role === "maintainer") return true;
  if (role === "triager" && (!isPR || TRIAGER_PR_COMMANDS.has(cmd.type))) return true;
  if (isPR) return false;
  if (cmd.type === "claim") return !cmd.force;
  return cmd.type === "unclaim" && (!cmd.target || sameLogin(cmd.target, actor));
}

class GitHubClient {
  constructor(owner, repo, token) {
    this.owner = owner;
    this.repo = repo;
    this.token = token;
    this.base = `https://api.github.com/repos/${owner}/${repo}`;
  }

  async request(method, urlPath, body = undefined, allowStatus = []) {
    const url = urlPath.startsWith("http") ? urlPath : `${this.base}${urlPath}`;
    const res = await fetch(url, {
      method,
      headers: {
        Authorization: `Bearer ${this.token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok && !allowStatus.includes(res.status)) {
      const text = await res.text();
      const err = new Error(`GitHub API ${method} ${urlPath} -> ${res.status}: ${text}`);
      err.status = res.status;
      throw err;
    }
    if (res.status === 204) return { status: 204, data: null };
    const text = await res.text();
    return { status: res.status, data: text ? JSON.parse(text) : null };
  }

  async roleOf(username, allowlist) {
    if (allowlist.has(username.toLowerCase())) return "maintainer";
    const { status, data } = await this.request(
      "GET",
      `/collaborators/${encodeURIComponent(username)}/permission`,
      undefined,
      [404, 403],
    );
    if (status !== 200 || !data) return "none";
    if (["admin", "maintain", "write"].includes(data.permission)) return "maintainer";
    return ["triage", "moderate"].includes((data.role_name || "").toLowerCase()) ? "triager" : "none";
  }

  async reactComment(commentId, content = "+1") {
    if (!commentId) return;
    await this.request(
      "POST",
      `/issues/comments/${commentId}/reactions`,
      { content },
      [404, 422],
    );
  }

  async ensureLabel(name) {
    const encoded = encodeURIComponent(name);
    const { status } = await this.request("GET", `/labels/${encoded}`, undefined, [404]);
    if (status === 200) return;
    const definition = LABEL_DEFINITIONS[name] || { color: LABEL_COLORS[name] || "ededed" };
    await this.request("POST", "/labels", { name, ...definition }, [422]);
  }

  async addLabels(issueNumber, names) {
    for (const name of names) await this.ensureLabel(name);
    await this.request("POST", `/issues/${issueNumber}/labels`, { labels: names });
  }

  async removeLabel(issueNumber, name) {
    await this.request(
      "DELETE",
      `/issues/${issueNumber}/labels/${encodeURIComponent(name)}`,
      undefined,
      [404],
    );
  }

  /** Make `state` the only state label on the issue or PR. */
  async setState(issueNumber, state, isPR) {
    const issue = await this.getIssue(issueNumber);
    const existing = (issue.labels || []).map((label) => label.name);
    const { add, remove } = planStateChange(existing, state, isPR);
    if (add.length > 0) await this.addLabels(issueNumber, add);
    for (const name of remove) await this.removeLabel(issueNumber, name);
  }

  async comment(issueNumber, body) {
    await this.request("POST", `/issues/${issueNumber}/comments`, { body });
  }

  async getIssue(issueNumber) {
    const { data } = await this.request("GET", `/issues/${issueNumber}`);
    return data;
  }
}

function sameLogin(a, b) {
  return (a || "").toLowerCase() === (b || "").toLowerCase();
}

async function claimAsContributor(gh, { issue, issueNumber, actor, others }) {
  const ready = (issue.labels || []).some((label) => label.name === ISSUE_STATES.READY);
  if (issue.state !== "open" || !ready) {
    await gh.comment(
      issueNumber,
      `@${actor} thanks for offering! This issue is not marked \`ready\` yet, so its scope may still change. Please claim it once it is.\n\n感谢愿意帮忙！本 issue 还没有标为 \`ready\`（可开工），范围可能还会变，标上之后再来认领吧。`,
    );
    return;
  }
  if (others.length > 0) {
    const names = others.map((u) => `@${u}`).join(", ");
    await gh.comment(
      issueNumber,
      `@${actor}, ${names} is already working on this. You can offer to help here, or pick another \`ready\` issue.\n\n${names} 已经在做了。可以在这里问问要不要帮忙，或者挑另一个 \`ready\` 的 issue。`,
    );
    return;
  }
  await gh.request("POST", `/issues/${issueNumber}/assignees`, { assignees: [actor] }, [422]);
  await gh.comment(
    issueNumber,
    `@${actor} it's yours. Open a PR to \`dev\` with \`Closes #${issueNumber}\`, or comment \`/unclaim\` if your plans change.\n\n已指派给你。请向 \`dev\` 提 PR 并写上 \`Closes #${issueNumber}\`；如果没空做了，评论 \`/unclaim\` 即可释放。`,
  );
}

async function runSelfTest() {
  const allow = parseMaintainersYaml(`
    # comment
    maintainers:
      - pancacake
      - @Alice-Dev
  `);
  assert.equal(allow.has("pancacake"), true);
  assert.equal(allow.has("alice-dev"), true);

  const cmds = parseCommands([
    "```",
    "/close invalid",
    "```",
    "/claim --force",
    "/label bug p1 win",
    "/ci",
    "/pancake 需要确认一下架构边界",
  ].join("\n"));
  assert.deepEqual(cmds, [
    { type: "claim", force: true },
    { type: "label", labels: ["bug", "P1", "windows"] },
    { type: "ci", rerun: false },
    { type: "pancake", note: "需要确认一下架构边界" },
  ]);

  assert.deepEqual(parseCommands("/close dup #2072"), [
    { type: "close", arg: "dup #2072" },
  ]);
  assert.deepEqual(parseCommands("/assign @foo @bar"), [
    { type: "assign", users: ["foo", "bar"] },
  ]);

  assert.deepEqual(parseCommands("/ready"), [{ type: "ready" }]);

  const guest = { role: "none", isPR: false, actor: "ann" };
  assert.equal(isAllowed({ type: "claim", force: false }, guest), true);
  assert.equal(isAllowed({ type: "claim", force: true }, guest), false);
  assert.equal(isAllowed({ type: "claim", force: false }, { ...guest, isPR: true }), false);
  assert.equal(isAllowed({ type: "unclaim", target: null }, guest), true);
  assert.equal(isAllowed({ type: "unclaim", target: "Ann" }, guest), true);
  assert.equal(isAllowed({ type: "unclaim", target: "bob" }, guest), false);
  for (const type of ["ready", "label", "close", "assign", "ci", "pancake"]) {
    assert.equal(isAllowed({ type }, guest), false);
  }
  const triager = { role: "triager", isPR: false, actor: "ann" };
  assert.equal(isAllowed({ type: "close" }, triager), true);
  assert.equal(isAllowed({ type: "close" }, { ...triager, isPR: true }), false);
  assert.equal(isAllowed({ type: "pancake" }, { ...triager, isPR: true }), true);
  assert.equal(isAllowed({ type: "close" }, { ...triager, role: "maintainer", isPR: true }), true);
  console.log("maintainer-commands self-test passed.");
}

async function main() {
  if (process.argv.includes("--self-test")) {
    await runSelfTest();
    return;
  }

  const repoFull = process.env.GITHUB_REPOSITORY || "";
  const [owner, repo] = repoFull.split("/");
  const token = process.env.GH_TOKEN || "";
  const issueNumber = Number(process.env.ISSUE_NUMBER || "0");
  const isPR = String(process.env.IS_PR || "").toLowerCase() === "true";
  const commentId = process.env.COMMENT_ID || "";
  const commentBody = process.env.COMMENT_BODY || "";
  const actor = process.env.COMMENT_USER || "";
  const issueAuthor = process.env.ISSUE_AUTHOR || "";
  const issueUrl = process.env.ISSUE_HTML_URL || "";
  const issueTitle = process.env.ISSUE_TITLE || "";

  const requested = parseCommands(commentBody);
  if (!requested.length) {
    console.log("No slash commands detected outside code blocks.");
    return;
  }

  const maintainersPath = path.resolve(".github/maintainers.yml");
  const allowlist = fs.existsSync(maintainersPath)
    ? parseMaintainersYaml(fs.readFileSync(maintainersPath, "utf8"))
    : new Set();

  const gh = new GitHubClient(owner, repo, token);
  const role = await gh.roleOf(actor, allowlist);
  const commands = requested.filter((cmd) => isAllowed(cmd, { role, isPR, actor }));
  if (!commands.length) {
    console.log(`Ignored slash command from @${actor} (role: ${role}).`);
    return;
  }

  await gh.reactComment(commentId, "+1");

  for (const cmd of commands) {
    if (cmd.type === "claim") {
      const issue = await gh.getIssue(issueNumber);
      const existing = (issue.assignees || []).map((a) => a.login);
      const others = existing.filter((u) => !sameLogin(u, actor));
      if (role === "none") {
        await claimAsContributor(gh, { issue, issueNumber, actor, others });
        continue;
      }
      if (others.length > 0 && !cmd.force) {
        await gh.comment(
          issueNumber,
          `⚠️ @${actor} 当前已由 ${others.map((u) => `@${u}`).join(", ")} 跟进中；如需交接接手请发送 \`/claim --force\`。`,
        );
        continue;
      }
      if (cmd.force && others.length > 0) {
        await gh.request("DELETE", `/issues/${issueNumber}/assignees`, { assignees: others }, [422]);
      }
      await gh.request("POST", `/issues/${issueNumber}/assignees`, { assignees: [actor] }, [422]);
      if (isPR) {
        await gh.addLabels(issueNumber, ["reviewing"]);
        if (!sameLogin(actor, issueAuthor)) {
          await gh.request(
            "POST",
            `/pulls/${issueNumber}/requested_reviewers`,
            { reviewers: [actor] },
            [422],
          );
        }
        await gh.comment(issueNumber, `👀 已由 Maintainer @${actor} 接手评审（Reviewing）。`);
      } else {
        await gh.comment(issueNumber, `🛠️ 已由 Maintainer @${actor} 接手跟进。`);
      }
    } else if (cmd.type === "unclaim") {
      const issue = await gh.getIssue(issueNumber);
      const existing = (issue.assignees || []).map((a) => a.login);
      if (role === "none" && !existing.some((u) => sameLogin(u, actor))) continue;
      const toRemove = cmd.target
        ? existing.filter((u) => sameLogin(u, cmd.target))
        : existing.some((u) => sameLogin(u, actor))
          ? [actor]
          : existing;
      if (toRemove.length > 0) {
        await gh.request("DELETE", `/issues/${issueNumber}/assignees`, { assignees: toRemove }, [422]);
      }
      if (isPR && toRemove.length > 0) {
        await gh.request(
          "DELETE",
          `/pulls/${issueNumber}/requested_reviewers`,
          { reviewers: toRemove },
          [422],
        );
      }
      if (existing.length <= toRemove.length) {
        await gh.removeLabel(issueNumber, isPR ? "reviewing" : "claimed");
      }
      await gh.comment(
        issueNumber,
        `🔄 已由 @${actor} 释放 #${issueNumber} 的认领状态，欢迎其他同学或 Maintainer 接手。`,
      );
    } else if (cmd.type === "assign") {
      const { status } = await gh.request(
        "POST",
        `/issues/${issueNumber}/assignees`,
        { assignees: cmd.users },
        [422],
      );
      if (!isPR) await gh.addLabels(issueNumber, ["claimed"]);
      const mentions = cmd.users.map((u) => `@${u}`).join(", ");
      if (status === 422) {
        await gh.comment(
          issueNumber,
          `📌 已标记由 ${mentions} 认领（GitHub 需本人在本单下任意评论一次后才可挂上侧边栏 Assignee）。`,
        );
      } else {
        await gh.comment(issueNumber, `✅ 已指派给 ${mentions} 跟进处理。`);
      }
    } else if (cmd.type === "label") {
      const states = cmd.labels.filter((name) => stateSet(isPR).has(name));
      const others = cmd.labels.filter((name) => !states.includes(name));
      if (others.length > 0) await gh.addLabels(issueNumber, others);
      if (states.length > 0) await gh.setState(issueNumber, states.at(-1), isPR);
    } else if (cmd.type === "unlabel") {
      for (const name of cmd.labels) {
        await gh.removeLabel(issueNumber, name);
      }
    } else if (cmd.type === "ready") {
      if (isPR) {
        await gh.comment(issueNumber, "ℹ️ `/ready` 仅在 Issue 下可用。");
        continue;
      }
      await gh.setState(issueNumber, ISSUE_STATES.READY, false);
      await gh.comment(
        issueNumber,
        `✅ This issue is ready to work on. Comment \`/claim\` to take it, then open a PR with \`Closes #${issueNumber}\`.\n\n本 issue 已可开工。评论 \`/claim\` 即可认领，提 PR 时请写上 \`Closes #${issueNumber}\`。`,
      );
    } else if (cmd.type === "need-info") {
      await gh.setState(issueNumber, isPR ? PR_STATES.AUTHOR : ISSUE_STATES.INFO, isPR);
      await gh.comment(
        issueNumber,
        [
          `你好 @${issueAuthor}，感谢反馈！为了帮我们更快定位问题，麻烦补充以下信息：`,
          "1. **DeepTutor 版本与运行方式**（桌面端 macOS/Windows 版本号、Docker 或源码 `dev` 分支 commit）",
          "2. **最小复现步骤**（具体点击路径或输入内容）",
          "3. **后端终端报错日志 / 浏览器控制台截图**（注意遮挡 API Key）",
          "",
          "补充后我们会第一时间继续跟进～",
        ].join("\n"),
      );
    } else if (cmd.type === "close") {
      const arg = cmd.arg || "";
      const dupMatch = arg.match(/^(?:dup|duplicate)\s+#?(\d+)/i);
      const fixedMatch = arg.match(/^(?:fixed|done)\s*(?:#?(\d+))?/i);
      const notPlanned = /^(?:not-planned|wontfix|stale|invalid)\b/i.exec(arg);

      let stateReason = "completed";
      if (dupMatch) {
        stateReason = "not_planned";
        await gh.addLabels(issueNumber, ["duplicate"]);
        await gh.comment(
          issueNumber,
          `感谢反馈！该问题与 #${dupMatch[1]} 重复，我们将统一在 #${dupMatch[1]} 跟进处理，本单先关闭～`,
        );
      } else if (fixedMatch) {
        stateReason = "completed";
        const refTxt = fixedMatch[1] ? ` #${fixedMatch[1]}` : "近期更新";
        await gh.comment(
          issueNumber,
          `感谢反馈！该问题已在${refTxt}中修复/完成，本单关闭；如更新到最新版本后仍有复现，欢迎随时留言重开。`,
        );
      } else if (notPlanned) {
        stateReason = "not_planned";
        const kw = notPlanned[0].toLowerCase();
        if (kw === "invalid" || kw === "stale" || kw === "wontfix") {
          await gh.addLabels(issueNumber, [kw]);
        }
        await gh.comment(
          issueNumber,
          "感谢反馈与讨论！综合当前维护方向与优先级，本单暂不纳入近期计划，先行关闭；后续如有新的上下文欢迎继续补充。",
        );
      }

      const patchBody = isPR ? { state: "closed" } : { state: "closed", state_reason: stateReason };
      await gh.request("PATCH", `/issues/${issueNumber}`, patchBody);
    } else if (cmd.type === "reopen") {
      await gh.request("PATCH", `/issues/${issueNumber}`, { state: "open" });
    } else if (cmd.type === "ci") {
      if (!isPR) {
        await gh.comment(issueNumber, `ℹ️ \`/ci\` 仅在 Pull Request 下可用。`);
        continue;
      }
      const { data: pr } = await gh.request("GET", `/pulls/${issueNumber}`);
      const headSha = pr?.head?.sha;
      const { data: runsData } = await gh.request(
        "GET",
        `/actions/runs?head_sha=${encodeURIComponent(headSha)}&per_page=30`,
      );
      const runs = runsData?.workflow_runs || [];
      const pendingRuns = runs.filter((r) => r.status === "action_required");
      const failedRuns = runs.filter(
        (r) =>
          r.status === "completed" &&
          ["failure", "timed_out", "cancelled", "startup_failure"].includes(r.conclusion),
      );

      if (pendingRuns.length === 0 && failedRuns.length === 0) {
        await gh.comment(
          issueNumber,
          `ℹ️ 当前 commit (\`${(headSha || "").slice(0, 7)}\`) 没有待审批（\`action_required\`）或失败的 CI 流水线。`,
        );
        continue;
      }

      const notes = [];
      if (pendingRuns.length > 0 && !cmd.rerun) {
        let approved = 0;
        let forbidden = false;
        for (const run of pendingRuns) {
          const { status } = await gh.request(
            "POST",
            `/actions/runs/${run.id}/approve`,
            undefined,
            [403, 404, 422],
          );
          if (status >= 200 && status < 300) approved += 1;
          else if (status === 403) forbidden = true;
        }
        if (approved > 0) {
          notes.push(`🚀 已由 @${actor} 放行 ${approved} 条待审批 CI 流水线。`);
        } else if (forbidden) {
          const links = pendingRuns.map((r) => `[${r.name}](${r.html_url})`).join("、");
          notes.push(
            `ℹ️ 默认 \`GITHUB_TOKEN\` 无法代点首次贡献者审批，请拥有 Maintain 权限的同学直接点开流水线点击 **Approve and run**：${links}`,
          );
        }
      }

      if (failedRuns.length > 0 && (cmd.rerun || pendingRuns.length === 0)) {
        let rerunCount = 0;
        for (const run of failedRuns) {
          const { status } = await gh.request(
            "POST",
            `/actions/runs/${run.id}/rerun-failed-jobs`,
            undefined,
            [403, 404, 422],
          );
          if (status >= 200 && status < 300) rerunCount += 1;
        }
        if (rerunCount > 0) {
          notes.push(`🔁 已由 @${actor} 触发重跑 ${rerunCount} 条失败的 CI 流水线。`);
        } else {
          const links = failedRuns.map((r) => `[${r.name}](${r.html_url})`).join("、");
          notes.push(`ℹ️ 未能自动重跑失败流水线，请直接点开重跑：${links}`);
        }
      }

      if (notes.length > 0) {
        await gh.comment(issueNumber, notes.join("\n\n"));
      }
    } else if (cmd.type === "pancake") {
      await gh.setState(issueNumber, ISSUE_STATES.DECISION, isPR);
      const noteLine = cmd.note ? `\n> **初审说明**：${cmd.note}` : "";
      await gh.comment(
        issueNumber,
        `🔔 @pancacake 本单由 Maintainer @${actor} 标记为需拍板（\`needs-pancake\`）。${noteLine}`,
      );
      const webhook = (process.env.FEISHU_ESCALATE_WEBHOOK || "").trim();
      if (webhook) {
        await fetch(webhook, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            msg_type: "text",
            content: {
              text: `🔔 [GitHub 需拍板] #${issueNumber} ${issueTitle}\n提交 Maintainer: @${actor}${cmd.note ? `\n说明: ${cmd.note}` : ""}\n链接: ${issueUrl}`,
            },
          }),
        }).catch(() => {});
      }
    }
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
