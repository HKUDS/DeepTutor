import test from "node:test";
import assert from "node:assert/strict";

import {
  countSelectedBookPages,
  selectedBooksToPayload,
  type SelectedBookReference,
} from "../lib/book-references";

const page = { bookId: "b1", bookTitle: "Book", pageId: "p1", pageTitle: "Page" };

test("count matches the de-duplicated payload", () => {
  const refs: SelectedBookReference[] = [
    { bookId: "b1", bookTitle: "Book", pages: [page, { ...page }] },
  ];

  const payload = selectedBooksToPayload(refs);
  assert.equal(countSelectedBookPages(refs), 1);
  assert.equal(
    payload.reduce((total, row) => total + row.page_ids.length, 0),
    1,
  );
});
