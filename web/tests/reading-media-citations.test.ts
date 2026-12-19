import test from "node:test";
import assert from "node:assert/strict";

import {
  MEDIA_TIME_HREF_PREFIX,
  linkifyMediaTimestamps,
  mediaTimeFromHref,
} from "../lib/reading-media-citations";

test("linkifies minute and hour timestamps", () => {
  assert.equal(
    linkifyMediaTimestamps("Compare [01:12] with [1:02:03]."),
    `Compare [01:12](${MEDIA_TIME_HREF_PREFIX}72) with [1:02:03](${MEDIA_TIME_HREF_PREFIX}3723).`,
  );
});

test("does not rewrite code or existing links", () => {
  assert.equal(linkifyMediaTimestamps("Use `[01:12]`."), "Use `[01:12]`.");
  assert.equal(
    linkifyMediaTimestamps("[01:12](https://example.com)"),
    "[01:12](https://example.com)",
  );
});

test("leaves timestamps inside math and URLs literal", () => {
  for (const input of ["$[01:12]$", "https://x/[01:12]"]) {
    assert.equal(linkifyMediaTimestamps(input), input);
  }
});

test("extracts only valid reading media anchors", () => {
  assert.equal(mediaTimeFromHref(`${MEDIA_TIME_HREF_PREFIX}72`), 72);
  assert.equal(mediaTimeFromHref(`${MEDIA_TIME_HREF_PREFIX}-1`), null);
  assert.equal(mediaTimeFromHref("#other"), null);
  assert.equal(mediaTimeFromHref(null), null);
});

test("links timestamps between currency amounts", () => {
  assert.equal(
    linkifyMediaTimestamps("Spend $5 at [00:12] or $10."),
    `Spend $5 at [00:12](${MEDIA_TIME_HREF_PREFIX}12) or $10.`,
  );
});

test("links timestamps between math delimiters written as separate code spans", () => {
  const text = "Write `\\(` before [00:12] and `\\)` after.";
  assert.equal(
    linkifyMediaTimestamps(text),
    `Write \`\\(\` before [00:12](${MEDIA_TIME_HREF_PREFIX}12) and \`\\)\` after.`,
  );
});
