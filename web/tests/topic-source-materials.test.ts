import test from "node:test";
import assert from "node:assert/strict";

import {
  selectedKeysForTopicSources,
  sourceMatchesCandidate,
  topicSourceIdentity,
  unmatchedTopicSources,
} from "../lib/topic-source-selection";

const kbSource = {
  kind: "knowledge_base",
  source_id: "精算模型与数据分析",
  label: "精算模型与数据分析",
  metadata: {},
};

const fileSource = {
  kind: "file",
  source_id: "精算风险管理-讲义.pdf",
  label: "精算风险管理-讲义.pdf",
  metadata: { kb_name: "中国准精算师考试知识库" },
};

const goalSource = {
  kind: "goal",
  source_id: "",
  label: "学习目标",
  metadata: {},
};

const kbCandidate = {
  // The dashboard source library qualifies the id; the stored row may only
  // have the bare name. They identify the same base.
  key: '["", "knowledge_base", "account:kb:精算模型与数据分析"]',
  kind: "knowledge_base",
  sourceId: "account:kb:精算模型与数据分析",
  label: "精算模型与数据分析",
};

const fileCandidate = {
  key: '["", "file", "中国准精算师考试知识库", "精算风险管理-讲义.pdf"]',
  kind: "file",
  sourceId: "精算风险管理-讲义.pdf",
  path: "精算风险管理-讲义.pdf",
  kbName: "中国准精算师考试知识库",
};

const unrelatedFileCandidate = {
  ...fileCandidate,
  key: '["", "file", "别的知识库", "精算风险管理-讲义.pdf"]',
  kbName: "别的知识库",
};

test("attached knowledge bases and files preselect their library rows", () => {
  assert.equal(sourceMatchesCandidate(kbSource, kbCandidate), true);
  assert.equal(sourceMatchesCandidate(fileSource, fileCandidate), true);

  const selected = selectedKeysForTopicSources(
    [goalSource, kbSource, fileSource],
    [kbCandidate, fileCandidate],
  );
  assert.deepEqual([...selected], [kbCandidate.key, fileCandidate.key]);
});

test("a file only matches the knowledge base that actually holds it", () => {
  assert.equal(
    sourceMatchesCandidate(fileSource, unrelatedFileCandidate),
    false,
  );
  assert.equal(
    sourceMatchesCandidate(
      { ...fileSource, source_id: "别的文件.pdf" },
      fileCandidate,
    ),
    false,
  );
});

test("the goal row is never treated as a library pick", () => {
  const selected = selectedKeysForTopicSources([goalSource], [
    { key: "goal-key", kind: "goal", sourceId: "" },
  ]);
  assert.equal(selected.size, 0);
});

test("materials the library no longer offers are reported as unmatched", () => {
  const unmatched = unmatchedTopicSources(
    [goalSource, kbSource, fileSource],
    [kbCandidate],
  );
  assert.deepEqual(
    unmatched.map((source) => source.source_id),
    ["精算风险管理-讲义.pdf"],
  );
});

test("identity survives a round-trip through the stored row", () => {
  assert.equal(
    topicSourceIdentity(fileSource),
    topicSourceIdentity({
      kind: "file",
      source_id: "精算风险管理-讲义.pdf",
      metadata: { kb_name: "中国准精算师考试知识库" },
    }),
  );
  assert.notEqual(
    topicSourceIdentity(fileSource),
    topicSourceIdentity({ ...fileSource, metadata: { kb_name: "别的知识库" } }),
  );
});

test("a bare knowledge-base name matches every qualified spelling", () => {
  for (const sourceId of [
    "精算模型与数据分析",
    "admin:kb:精算模型与数据分析",
    "user:kb:精算模型与数据分析",
    "account:kb:精算模型与数据分析",
  ]) {
    assert.equal(
      sourceMatchesCandidate(kbSource, {
        ...kbCandidate,
        sourceId,
        key: sourceId,
      }),
      true,
      sourceId,
    );
    assert.equal(
      topicSourceIdentity({ ...kbSource, source_id: sourceId }),
      topicSourceIdentity(kbSource),
      sourceId,
    );
  }
});

test("a same-name base in a different workspace does not match", () => {
  assert.equal(
    sourceMatchesCandidate(kbSource, {
      ...kbCandidate,
      content_workspace_id: "workspace-b",
    }),
    false,
  );
});
