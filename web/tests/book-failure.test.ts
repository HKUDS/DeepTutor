import assert from "node:assert/strict";
import test from "node:test";

import { describeBookRequestFailure } from "../lib/book-failure";

const cases: Array<[string, RegExp, boolean]> = [
  ["[deeptutor] Error: HTTP 400: {'code': 'invalid_request'}", /did not accept/, true],
  ["Error: HTTP 401: bad key", /credentials/, true],
  ["Error: HTTP 429: slow down", /quota/, true],
  ["Error: HTTP 503: down", /could not be reached/, false],
  ["Book WebSocket connection failed", /could not be reached/, false],
  ["Book creation is not allowed", /Something went wrong/, false],
];

for (const [raw, message, checkModel] of cases) {
  test(`advice for: ${raw}`, () => {
    const failure = describeBookRequestFailure(new Error(raw));
    assert.match(failure.message, message);
    assert.equal(failure.checkModel, checkModel);
  });
}
