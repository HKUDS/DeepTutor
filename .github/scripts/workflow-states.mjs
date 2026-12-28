/**
 * Shared vocabulary for the issue and pull request workflow.
 *
 * Every open issue and pull request carries exactly one state label. The label
 * says whose turn it is; the assignee says who is responsible.
 */

export const ISSUE_STATES = {
  TRIAGE: "needs-triage",
  INFO: "needs-info",
  READY: "ready",
  RELEASE: "awaiting-release",
  DECISION: "needs-pancake",
};

export const PR_STATES = {
  REVIEW: "needs-review",
  AUTHOR: "needs-author",
  MERGE: "ready-to-merge",
  DECISION: "needs-pancake",
};

export const ROADMAP_LABEL = "roadmap";

export const LABEL_DEFINITIONS = {
  "needs-triage": { color: "ededed", description: "Issue team: not triaged yet" },
  "needs-info": { color: "d876e3", description: "Waiting for the reporter to add details" },
  ready: { color: "0e8a16", description: "Agreed and clearly scoped. Anyone can /claim it" },
  "awaiting-release": { color: "c2e0c6", description: "Fix merged, ships in the next release" },
  "needs-pancake": { color: "d93f0b", description: "Needs a decision from the project lead" },
  "needs-review": { color: "1d76db", description: "PR team: waiting for a review" },
  "needs-author": { color: "fbca04", description: "Changes requested, waiting for the author" },
  "ready-to-merge": { color: "0e8a16", description: "Approved, waiting to be merged" },
  roadmap: { color: "5319e7", description: "Part of the public roadmap (#498)" },
};

const ISSUE_STATE_SET = new Set(Object.values(ISSUE_STATES));
const PR_STATE_SET = new Set(Object.values(PR_STATES));

export function stateSet(isPR) {
  return isPR ? PR_STATE_SET : ISSUE_STATE_SET;
}

/** Labels to add and remove so that `target` is the only state label left. */
export function planStateChange(existingLabels, target, isPR) {
  const existing = new Set(existingLabels);
  const known = stateSet(isPR);
  return {
    add: target && !existing.has(target) ? [target] : [],
    remove: [...existing].filter((name) => known.has(name) && name !== target),
  };
}

const CLOSING = /\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)/gi;
const RELATED = /\brelated\s+to\s*:?\s+#(\d+)/gi;

function numbers(text, pattern) {
  return [...new Set([...text.matchAll(pattern)].map((m) => Number(m[1])))];
}

/** Issue numbers a PR description says it closes, and those it only relates to. */
export function linkedIssues(body) {
  const text = (body || "").replace(/<!--[\s\S]*?-->/g, "").replace(/```[\s\S]*?```/g, "");
  const closes = numbers(text, CLOSING);
  return { closes, related: numbers(text, RELATED).filter((n) => !closes.includes(n)) };
}
