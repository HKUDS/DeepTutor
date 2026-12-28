import test from "node:test";
import assert from "node:assert/strict";

import {
  BookSocketOperationError,
  BookSocketOutcomeUnknownError,
  runBookSocketOperation,
  type BookSocketLike,
  type BookWsEvent,
} from "../lib/book-ws-operation";

class FakeBookSocket implements BookSocketLike {
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  sent: string[] = [];
  closeCalls = 0;

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.closeCalls += 1;
  }

  open(): void {
    this.onopen?.(new Event("open"));
  }

  message(event: BookWsEvent): void {
    this.onmessage?.({ data: JSON.stringify(event) } as MessageEvent<string>);
  }

  fail(): void {
    this.onerror?.(new Event("error"));
  }

  disconnect(): void {
    this.onclose?.({ code: 1006, reason: "network reset" } as CloseEvent);
  }
}

test("long-running book operation stays pending through progress and resolves on its result event", async () => {
  const socket = new FakeBookSocket();
  const progress: string[] = [];
  const operation = runBookSocketOperation<{
    type: string;
    book: { id: string };
  }>(() => socket, {
    message: {
      type: "confirm_proposal",
      book_id: "book-1",
      proposal: { title: "Test" },
    },
    resultType: "confirm_proposal_result",
    onEvent: (event) => progress.push(event.type),
  });

  socket.open();
  assert.deepEqual(JSON.parse(socket.sent[0]), {
    type: "confirm_proposal",
    book_id: "book-1",
    proposal: { title: "Test" },
  });

  socket.message({ type: "stage_start", stage: "spine" });
  socket.message({ type: "content", content: "working" });
  assert.equal(socket.closeCalls, 0);

  socket.message({
    type: "confirm_proposal_result",
    book: { id: "book-1" },
  });

  const result = await operation;
  assert.equal(result.book.id, "book-1");
  assert.deepEqual(progress, [
    "stage_start",
    "content",
    "confirm_proposal_result",
  ]);
  assert.equal(socket.closeCalls, 1);
});

test("book operation rejects backend error frames and closes its socket", async () => {
  const socket = new FakeBookSocket();
  const operation = runBookSocketOperation(() => socket, {
    message: { type: "compile_page", book_id: "book-1", page_id: "page-1" },
    resultType: "compile_page_result",
  });

  socket.open();
  socket.message({ type: "error", content: "provider unavailable" });

  await assert.rejects(operation, /provider unavailable/);
  assert.equal(socket.closeCalls, 1);
});

test("book operation preserves structured revision conflicts", async () => {
  const socket = new FakeBookSocket();
  const operation = runBookSocketOperation(() => socket, {
    message: { type: "compile_page", book_id: "book-1", page_id: "page-1" },
    resultType: "compile_page_result",
  });

  socket.open();
  socket.message({
    type: "error",
    content: "The book was updated by another collaborator.",
    status: 409,
    code: "book_revision_conflict",
    current_revision: 7,
  });

  await assert.rejects(operation, (error: unknown) => {
    assert.ok(error instanceof BookSocketOperationError);
    assert.equal(error.status, 409);
    assert.equal(error.code, "book_revision_conflict");
    assert.equal(error.currentRevision, 7);
    return true;
  });
  assert.equal(socket.closeCalls, 1);
});

test("book operation rejects when the socket closes before a result", async () => {
  const socket = new FakeBookSocket();
  const operation = runBookSocketOperation(() => socket, {
    message: { type: "compile_page", book_id: "book-1", page_id: "page-1" },
    resultType: "compile_page_result",
  });

  socket.open();
  socket.disconnect();

  await assert.rejects(operation, /closed before compile_page_result/);
  assert.equal(socket.closeCalls, 0);
});

test("book operation times out when the socket stays open without progress", async () => {
  const socket = new FakeBookSocket();
  const operation = runBookSocketOperation(() => socket, {
    message: { type: "compile_page", book_id: "book-1", page_id: "page-1" },
    resultType: "compile_page_result",
    idleTimeoutMs: 5,
  });

  socket.open();

  await assert.rejects(operation, /timed out waiting for compile_page_result/);
  assert.equal(socket.closeCalls, 1);
});

const create = (socket: FakeBookSocket, idleTimeoutMs?: number) =>
  runBookSocketOperation(() => socket, {
    message: { type: "create", user_intent: "Probability" },
    resultType: "create_result",
    idleTimeoutMs,
  });
const isUnknown = (error: unknown) =>
  error instanceof BookSocketOutcomeUnknownError;

test("silence after the message was sent leaves the outcome unknown", async () => {
  for (const lose of [
    (socket: FakeBookSocket) => socket.disconnect(),
    (socket: FakeBookSocket) => socket.fail(),
    () => undefined, // Nothing happens until the idle timeout.
  ]) {
    const socket = new FakeBookSocket();
    const operation = create(socket, 5);
    socket.open();
    lose(socket);
    await assert.rejects(operation, isUnknown);
    assert.equal(socket.sent.length, 1);
  }
});

test("a message that was never sent, or was answered, is a plain failure", async () => {
  const unopened = new FakeBookSocket();
  const never = create(unopened);
  unopened.fail();
  await assert.rejects(never, (error: unknown) => !isUnknown(error));
  assert.equal(unopened.sent.length, 0);

  const stalled = create(new FakeBookSocket(), 5);
  await assert.rejects(stalled, (error: unknown) => !isUnknown(error));

  const answered = new FakeBookSocket();
  const refused = create(answered);
  answered.open();
  answered.message({ type: "error", content: "Request timed out" });
  await assert.rejects(refused, (error: unknown) => !isUnknown(error));
});
