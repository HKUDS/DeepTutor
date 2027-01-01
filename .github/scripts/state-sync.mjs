#!/usr/bin/env node
/**
 * Keeps the state labels of issues and pull requests in step with what
 * actually happened, so nobody has to maintain them by hand.
 *
 * It only touches labels, review requests and three kinds of comment (fix
 * merged, fix released, feature PR without an issue). The one thing it closes
 * is an issue whose fix is contained in a published release. It never merges,
 * approves or closes a pull request.
 *
 * Review events on fork PRs run with a read-only token, so review results are
 * picked up by the scheduled run instead.
 *
 * DRY_RUN=1 prints every write instead of sending it.
 */

import assert from "node:assert/strict";
import fs from "node:fs";

import {
  ISSUE_STATES,
  LABEL_DEFINITIONS,
  PR_STATES,
  ROADMAP_LABEL,
  linkedIssues,
  planStateChange,
  stateSet,
} from "./workflow-states.mjs";

const REVIEWER_ASSOCIATIONS = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);
const MERGED_MARKER = /<!-- state-sync:merged pr=(\d+) sha=([0-9a-f]{7,40}) -->/g;
const LOOKBACK_HOURS = 3;

export function decidePrState({ draft, labels, author, headSha, reviews }) {
  if (labels.includes(PR_STATES.DECISION)) return { state: PR_STATES.DECISION, rerequest: [] };
  if (draft) return { state: null, rerequest: [] };

  const latest = new Map();
  for (const review of reviews) {
    const login = review.user?.login;
    if (!login || login === author || !REVIEWER_ASSOCIATIONS.has(review.author_association)) continue;
    if (["APPROVED", "CHANGES_REQUESTED", "DISMISSED"].includes(review.state)) latest.set(login, review);
  }
  const opinions = [...latest.entries()];
  const blocking = opinions.filter(([, r]) => r.state === "CHANGES_REQUESTED");
  if (blocking.some(([, r]) => r.commit_id === headSha)) {
    return { state: PR_STATES.AUTHOR, rerequest: [] };
  }
  if (blocking.length > 0) {
    return { state: PR_STATES.REVIEW, rerequest: blocking.map(([login]) => login) };
  }
  const approved = opinions.some(([, r]) => r.state === "APPROVED");
  return { state: approved ? PR_STATES.MERGE : PR_STATES.REVIEW, rerequest: [] };
}

export function decideIssueState({ labels, addedLabel, author, lastCommenter }) {
  const known = stateSet(false);
  if (addedLabel && known.has(addedLabel)) return addedLabel;
  const current = Object.values(ISSUE_STATES).filter((name) => labels.includes(name));
  if (current.length === 0) return ISSUE_STATES.TRIAGE;
  if (current.length === 1 && current[0] === ISSUE_STATES.INFO && lastCommenter === author) {
    return ISSUE_STATES.TRIAGE;
  }
  // A person moved it on by adding a label: the latest step in the flow wins.
  return [
    ISSUE_STATES.DECISION,
    ISSUE_STATES.RELEASE,
    ISSUE_STATES.READY,
    ISSUE_STATES.INFO,
    ISSUE_STATES.TRIAGE,
  ].find((name) => current.includes(name));
}

export function mergedFixes(comments) {
  const fixes = new Map();
  for (const comment of comments) {
    if (comment.user?.type !== "Bot") continue;
    for (const [, pr, sha] of (comment.body || "").matchAll(MERGED_MARKER)) fixes.set(Number(pr), sha);
  }
  return [...fixes].map(([pr, sha]) => ({ pr, sha }));
}

export function needsIssueReminder({ title, body }) {
  const { closes, related } = linkedIssues(body);
  return /^feat(?:\([^)]+\))?!?\s*:/i.test(title || "") && closes.length + related.length === 0;
}

class GitHub {
  constructor(repo, token, dryRun) {
    this.base = `https://api.github.com/repos/${repo}`;
    this.token = token;
    this.dryRun = dryRun;
  }

  async request(method, path, body, allowStatus = []) {
    if (this.dryRun && method !== "GET") {
      console.log(`[dry-run] ${method} ${path} ${JSON.stringify(body ?? {})}`);
      return null;
    }
    const res = await fetch(`${this.base}${path}`, {
      method,
      headers: {
        ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (allowStatus.includes(res.status)) return null;
    if (!res.ok) {
      const error = new Error(`GitHub API ${method} ${path} -> ${res.status}: ${await res.text()}`);
      error.rateLimited = res.status === 429 || res.headers.get("x-ratelimit-remaining") === "0";
      throw error;
    }
    return res.status === 204 ? null : res.json();
  }

  async pages(path, keepGoing = () => true) {
    const items = [];
    for (let page = 1; ; page += 1) {
      const join = path.includes("?") ? "&" : "?";
      const batch = await this.request("GET", `${path}${join}per_page=100&page=${page}`);
      items.push(...batch);
      if (batch.length < 100 || !keepGoing(batch)) return items;
    }
  }

  async setState(number, existingLabels, target, isPR) {
    const { add, remove } = planStateChange(existingLabels, target, isPR);
    if (add.length > 0) await this.addLabels(number, add);
    for (const name of remove) {
      await this.request("DELETE", `/issues/${number}/labels/${encodeURIComponent(name)}`, undefined, [404]);
    }
    return add.length + remove.length > 0;
  }

  async addLabels(number, labels) {
    await this.request("POST", `/issues/${number}/labels`, { labels });
  }

  async comment(number, body) {
    await this.request("POST", `/issues/${number}/comments`, { body });
  }
}

const labelNames = (item) => (item.labels || []).map((label) => label.name);

async function ensureLabels(gh) {
  const existing = new Set((await gh.pages("/labels")).map((label) => label.name));
  for (const [name, definition] of Object.entries(LABEL_DEFINITIONS)) {
    if (!existing.has(name)) await gh.request("POST", "/labels", { name, ...definition }, [422]);
  }
}

async function syncIssue(gh, issue, addedLabel) {
  const labels = labelNames(issue);
  let lastCommenter;
  if (labels.includes(ISSUE_STATES.INFO) && issue.comments > 0) {
    const [last] = await gh.request("GET", `/issues/${issue.number}/comments?per_page=1&page=${issue.comments}`);
    lastCommenter = last?.user?.login;
  }
  const state = decideIssueState({ labels, addedLabel, author: issue.user?.login, lastCommenter });
  return gh.setState(issue.number, labels, state, false);
}

async function syncPr(gh, pr) {
  const labels = labelNames(pr);
  const reviews = pr.draft ? [] : await gh.pages(`/pulls/${pr.number}/reviews`);
  const { state, rerequest } = decidePrState({
    draft: pr.draft,
    labels,
    author: pr.user?.login,
    headSha: pr.head.sha,
    reviews,
  });
  const changed = await gh.setState(pr.number, labels, state, true);
  // Only on the change itself, so a reviewer is asked once per round.
  if (changed && rerequest.length > 0) {
    await gh.request("POST", `/pulls/${pr.number}/requested_reviewers`, { reviewers: rerequest }, [422]);
  }
  return changed;
}

async function labelRoadmapPr(gh, pr) {
  if (labelNames(pr).includes(ROADMAP_LABEL)) return;
  const { closes, related } = linkedIssues(pr.body);
  for (const number of [...closes, ...related].slice(0, 10)) {
    const issue = await gh.request("GET", `/issues/${number}`, undefined, [404, 410]);
    if (issue && !issue.pull_request && labelNames(issue).includes(ROADMAP_LABEL)) {
      await gh.addLabels(pr.number, [ROADMAP_LABEL]);
      return;
    }
  }
}

async function onPrMerged(gh, pr) {
  await gh.setState(pr.number, labelNames(pr), null, true);
  for (const number of linkedIssues(pr.body).closes.slice(0, 10)) {
    const issue = await gh.request("GET", `/issues/${number}`, undefined, [404, 410]);
    if (!issue || issue.pull_request || issue.state !== "open") continue;
    const fixes = mergedFixes(await gh.pages(`/issues/${number}/comments`));
    if (fixes.some((fix) => fix.pr === pr.number)) continue;
    await gh.setState(number, labelNames(issue), ISSUE_STATES.RELEASE, false);
    await gh.comment(
      number,
      [
        `#${pr.number} is merged and will ship in the next release. This issue closes once it is out.`,
        `#${pr.number} 已合并，会随下一个版本发布，发布后本 issue 会自动关闭。`,
        `<!-- state-sync:merged pr=${pr.number} sha=${pr.merge_commit_sha} -->`,
      ].join("\n\n"),
    );
  }
}

async function onRelease(gh, tag) {
  const label = encodeURIComponent(ISSUE_STATES.RELEASE);
  for (const issue of await gh.pages(`/issues?state=open&labels=${label}`)) {
    if (issue.pull_request) continue;
    const fixes = mergedFixes(await gh.pages(`/issues/${issue.number}/comments`));
    if (fixes.length === 0) continue;
    let shipped = true;
    for (const { sha } of fixes) {
      const diff = await gh.request("GET", `/compare/${encodeURIComponent(tag)}...${sha}`, undefined, [404]);
      if (!diff || !["behind", "identical"].includes(diff.status)) shipped = false;
    }
    if (!shipped) continue;
    await gh.comment(
      issue.number,
      `Released in ${tag}. If you still see the problem after updating, comment here and we will reopen it.\n\n已随 ${tag} 发布。更新后如果仍能复现，请在这里留言，我们会重新打开。`,
    );
    await gh.setState(issue.number, labelNames(issue), null, false);
    await gh.request("PATCH", `/issues/${issue.number}`, { state: "closed", state_reason: "completed" });
  }
}

async function onPrEvent(gh, action, pr) {
  if (action === "closed") {
    if (pr.merged) await onPrMerged(gh, pr);
    else await gh.setState(pr.number, labelNames(pr), null, true);
    return;
  }
  if (pr.state !== "open") return;
  await labelRoadmapPr(gh, pr);
  await syncPr(gh, pr);
  if (action === "opened" && !pr.draft && needsIssueReminder(pr)) {
    await gh.comment(
      pr.number,
      "Thanks for the PR! New features need an agreed issue. Please add `Closes #123` (or `Related to #123` for one part of a larger task) to the description, or open a feature request first.\n\n感谢提交！新功能需要先有对应的 issue。请在描述里补上 `Closes #编号`（如果只完成了其中一部分，写 `Related to #编号`），还没有 issue 的话请先提一个 feature request。",
    );
  }
}

async function sweep(gh, full) {
  const cutoff = full ? "" : new Date(Date.now() - LOOKBACK_HOURS * 3600e3).toISOString();
  const recent = (items) => items.filter((item) => item.updated_at >= cutoff);
  const more = (batch) => batch.at(-1).updated_at >= cutoff;
  const query = "state=open&sort=updated&direction=desc";
  const issues = recent(await gh.pages(`/issues?${query}`, more)).filter((item) => !item.pull_request);
  const prs = recent(await gh.pages(`/pulls?${query}`, more));

  let changed = 0;
  const failed = [];
  for (const [kind, items, sync] of [["issue", issues, syncIssue], ["PR", prs, syncPr]]) {
    for (const item of items) {
      try {
        if (await sync(gh, item)) changed += 1;
      } catch (error) {
        // The next run picks up where this one stopped.
        if (error.rateLimited) throw error;
        failed.push(`${kind} #${item.number}: ${error.message}`);
      }
    }
  }
  console.log(`Checked ${issues.length} issues and ${prs.length} PRs, updated ${changed}.`);
  if (failed.length > 0) throw new Error(`${failed.length} failed:\n${failed.join("\n")}`);
}

function selfTest() {
  const review = (login, state, commit_id, author_association = "COLLABORATOR") => ({
    user: { login }, state, commit_id, author_association,
  });
  const pr = (reviews, extra = {}) =>
    decidePrState({ draft: false, labels: [], author: "ann", headSha: "new", reviews, ...extra });

  assert.equal(pr([]).state, "needs-review");
  assert.equal(pr([], { draft: true }).state, null);
  assert.equal(pr([review("bob", "CHANGES_REQUESTED", "new")]).state, "needs-author");
  assert.deepEqual(pr([review("bob", "CHANGES_REQUESTED", "old")]), {
    state: "needs-review", rerequest: ["bob"],
  });
  assert.equal(
    pr([review("bob", "CHANGES_REQUESTED", "old"), review("bob", "APPROVED", "new")]).state,
    "ready-to-merge",
  );
  assert.equal(
    pr([review("bob", "APPROVED", "new"), review("eve", "CHANGES_REQUESTED", "new")]).state,
    "needs-author",
  );
  assert.equal(pr([review("bob", "APPROVED", "new"), review("bob", "COMMENTED", "new")]).state, "ready-to-merge");
  assert.equal(pr([review("bob", "APPROVED", "new"), review("bob", "DISMISSED", "new")]).state, "needs-review");
  // Outside approvals are welcome but do not decide.
  assert.equal(pr([review("guest", "APPROVED", "new", "CONTRIBUTOR")]).state, "needs-review");
  assert.equal(pr([review("ann", "APPROVED", "new")]).state, "needs-review");
  assert.equal(pr([review("bob", "APPROVED", "new")], { labels: ["needs-pancake"] }).state, "needs-pancake");

  const issue = (labels, extra = {}) => decideIssueState({ labels, author: "ann", ...extra });
  assert.equal(issue(["bug"]), "needs-triage");
  assert.equal(issue(["ready"]), "ready");
  assert.equal(issue(["needs-triage", "ready"]), "ready");
  assert.equal(issue(["ready", "needs-info"], { addedLabel: "needs-info" }), "needs-info");
  assert.equal(issue(["ready", "bug"], { addedLabel: "bug" }), "ready");
  assert.equal(issue(["needs-info"], { lastCommenter: "ann" }), "needs-triage");
  assert.equal(issue(["needs-info"], { lastCommenter: "bob" }), "needs-info");

  assert.deepEqual(planStateChange(["bug", "ready", "needs-triage"], "ready", false), {
    add: [], remove: ["needs-triage"],
  });
  assert.deepEqual(planStateChange(["bug", "needs-review"], null, true), { add: [], remove: ["needs-review"] });

  assert.deepEqual(linkedIssues("Closes #12, fixes #13\nRelated to #14 and closes other/repo#9"), {
    closes: [12, 13], related: [14],
  });
  assert.deepEqual(linkedIssues("<!-- Closes #1 -->\nCloses #"), { closes: [], related: [] });

  const bot = { type: "Bot" };
  assert.deepEqual(
    mergedFixes([
      { user: bot, body: "<!-- state-sync:merged pr=7 sha=abcdef1 -->" },
      { user: { type: "User" }, body: "<!-- state-sync:merged pr=8 sha=abcdef2 -->" },
    ]),
    [{ pr: 7, sha: "abcdef1" }],
  );
  assert.equal(needsIssueReminder({ title: "feat(web): x", body: "" }), true);
  assert.equal(needsIssueReminder({ title: "feat(web): x", body: "Related to #3" }), false);
  assert.equal(needsIssueReminder({ title: "fix(web): x", body: "" }), false);
  console.log("state-sync self-test passed.");
}

async function main() {
  if (process.argv.includes("--self-test")) return selfTest();

  const gh = new GitHub(process.env.GITHUB_REPOSITORY, process.env.GH_TOKEN, process.env.DRY_RUN === "1");
  const event = process.env.GITHUB_EVENT_NAME;
  const payload = process.env.GITHUB_EVENT_PATH
    ? JSON.parse(fs.readFileSync(process.env.GITHUB_EVENT_PATH, "utf8"))
    : {};

  await ensureLabels(gh);
  if (event === "pull_request_target") return onPrEvent(gh, payload.action, payload.pull_request);
  if (event === "release") return onRelease(gh, payload.release.tag_name);
  if (event === "issues") {
    // Re-read: labels may have changed again while this run was queued.
    const issue = await gh.request("GET", `/issues/${payload.issue.number}`);
    if (issue.state !== "open") return undefined;
    const added = payload.action === "labeled" ? payload.label?.name : undefined;
    return syncIssue(gh, issue, labelNames(issue).includes(added) ? added : undefined);
  }
  return sweep(gh, process.env.FULL_SWEEP === "true");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
