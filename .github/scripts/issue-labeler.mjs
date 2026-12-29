#!/usr/bin/env node
/**
 * Label issues filed from the feedback form inside DeepTutor.
 *
 * GitHub drops labels sent by anyone who cannot push to the repository, so the
 * form records its answers in the last line of the issue instead:
 *
 *   <!-- deeptutor-feedback kind=bug install=desktop os=windows -->
 *
 * Anyone can write that line, so its values only choose from the labels below.
 * `deeptutor/services/feedback/report.py` writes it.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const KIND_LABELS = {
  bug: "bug",
  idea: "enhancement",
  question: "question",
  docs: "documentation",
};
const DESKTOP_SYSTEM_LABELS = { macos: "macos", windows: "windows" };

const MARKER_RE = /<!-- deeptutor-feedback ([a-z0-9= ]{1,200}) -->\s*$/;

export function labelsFor(body) {
  const marker = MARKER_RE.exec(body || "");
  if (!marker) return [];
  const facts = new Map(marker[1].split(" ").map((pair) => pair.split("=")));
  const pick = (table, key) => (Object.hasOwn(table, key) ? [table[key]] : []);
  const labels = pick(KIND_LABELS, facts.get("kind"));
  // The system matters for the packaged app; elsewhere it names the server.
  if (facts.get("install") === "desktop") {
    labels.push("desktop", ...pick(DESKTOP_SYSTEM_LABELS, facts.get("os")));
  }
  return labels;
}

function runSelfTest() {
  const issue = (facts) => `### Describe the bug\n\nIt broke.\n\n<!-- deeptutor-feedback ${facts} -->\n`;
  assert.deepEqual(labelsFor(issue("kind=bug install=desktop os=windows")), [
    "bug",
    "desktop",
    "windows",
  ]);
  assert.deepEqual(labelsFor(issue("kind=idea install=docker os=linux")), ["enhancement"]);
  assert.deepEqual(labelsFor(issue("kind=question install=desktop os=linux")), [
    "question",
    "desktop",
  ]);
  assert.deepEqual(labelsFor(issue("kind=docs install=pypi os=macos")), ["documentation"]);
  // Values nobody offered, quoted markers and ordinary issues add nothing.
  assert.deepEqual(labelsFor(issue("kind=constructor install=source os=macos")), []);
  assert.deepEqual(labelsFor(`${issue("kind=bug install=source os=macos")}More text.`), []);
  assert.deepEqual(labelsFor("### Describe the bug\n\nIt broke."), []);
  assert.deepEqual(labelsFor(null), []);
  console.log("issue-labeler self-test passed.");
}

async function main() {
  if (process.argv.includes("--self-test")) {
    runSelfTest();
    return;
  }
  const { issue, repository } = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, "utf8"));
  const labels = labelsFor(issue.body);
  if (labels.length === 0) {
    console.log(`Issue #${issue.number}: nothing to add.`);
    return;
  }
  const response = await fetch(
    `https://api.github.com/repos/${repository.full_name}/issues/${issue.number}/labels`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${process.env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ labels }),
    },
  );
  if (!response.ok) {
    throw new Error(`GitHub API labels -> ${response.status}: ${await response.text()}`);
  }
  console.log(`Issue #${issue.number}: applied [${labels.join(", ")}].`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
