import assert from "node:assert/strict";
import test from "node:test";

import { waitForReplyLanguageSave } from "../features/chat/controllers/reply-language-save";

test("a failed selector save blocks sending in the old language", async () => {
  assert.equal(await waitForReplyLanguageSave(Promise.reject(new Error("Save failed"))), false);
  assert.equal(await waitForReplyLanguageSave(Promise.resolve()), true);
  assert.equal(await waitForReplyLanguageSave(null), true);
});
