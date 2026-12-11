import assert from "node:assert/strict";
import test from "node:test";
import { changedBlocks, changedWords } from "../src/review/diff.ts";

function block(text, options = {}) {
  return { id: "test", section: "setup", title: "Setup", kind: "p", text, ...options };
}

test("an insertion leaves lower unchanged blocks alone", () => {
  const intro = block("Intro");
  const setup = block("Install DeepTutor");
  const finish = block("Start DeepTutor");
  const middle = block("Choose a provider");
  assert.deepEqual(changedBlocks([intro, setup, finish], [intro, setup, middle, finish]), [
    { type: "added", current: middle },
  ]);
});

test("changes in wording, links, and original markup produce a modified block", () => {
  for (const patch of [
    { text: "Choose a provider" },
    { links: ["/models/new/"] },
    { signature: "new-markup" },
  ]) {
    const previous = block("Configure a model", { links: ["/models/"], signature: "markup" });
    const current = { ...previous, ...patch };
    assert.deepEqual(changedBlocks([previous], [current]), [
      { type: "modified", previous, current },
    ]);
  }
});

test("a deleted paragraph stays in the change list", () => {
  const first = block("One");
  const middle = block("Two");
  const last = block("Three");
  assert.deepEqual(changedBlocks([first, middle, last], [first, last]), [
    { type: "deleted", previous: middle },
  ]);
});

test("the diff retains whitespace and isolates rewritten Chinese words", () => {
  const before = "选择 OpenAI，并验证连接。";
  const after = "选择 DeepSeek，并验证连接。";
  const diff = changedWords(before, after, "zh");
  assert.deepEqual(diff.filter(({ type }) => type !== "equal"), [
    { type: "deleted", text: "OpenAI" },
    { type: "added", text: "DeepSeek" },
  ]);
  assert.equal(diff.filter(({ type }) => type !== "added").map(({ text }) => text).join(""), before);
  assert.equal(diff.filter(({ type }) => type !== "deleted").map(({ text }) => text).join(""), after);
});
