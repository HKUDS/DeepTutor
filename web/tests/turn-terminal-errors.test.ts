import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";

function assertGuardBeforeReset(
  source: string,
  reset: string,
  label: string,
): void {
  const errorStart = source.indexOf('if (event.type === "error")');
  const guard = source.indexOf("event.metadata.turn_terminal === false", errorStart);
  const resetStart = source.indexOf(reset, errorStart);
  assert.notEqual(errorStart, -1, `${label}: missing error branch`);
  assert.notEqual(guard, -1, `${label}: missing terminal guard`);
  assert.ok(
    guard < resetStart,
    `${label}: the terminal check must run before ${reset}`,
  );
}

test("Page Chat keeps streaming after a protocol-level error", () => {
  const source = readFileSync(
    path.resolve(
      process.cwd(),
      "app/(shell)/(workspace)/learning/books/components/BookChatPanel.tsx",
    ),
    "utf8",
  );
  assertGuardBeforeReset(source, "turnIdRef.current = null;", "Page Chat");
});

test("Whisper keeps streaming after a protocol-level error", () => {
  const source = readFileSync(
    path.resolve(process.cwd(), "app/(shell)/(workspace)/whisper/page.tsx"),
    "utf8",
  );
  assertGuardBeforeReset(source, "setBusy(false);", "Whisper");
});
