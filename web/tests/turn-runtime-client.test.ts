import assert from "node:assert/strict";
import test from "node:test";
import { CommandDeliveryError } from "../features/chat/transport/command-delivery";

import {
  buildCancelTurn,
  buildSubmitUserReply,
} from "../contracts/parse/turn-command";
import {
  TurnRuntimeClient,
  type RuntimeScheduler,
} from "../features/chat/transport/TurnRuntimeClient";
import {
  SOCKET_CONNECTING,
  SOCKET_OPEN,
  type TurnSocket,
} from "../features/chat/transport/socket";

class FakeSocket implements TurnSocket {
  readyState = SOCKET_CONNECTING;
  sent: Record<string, unknown>[] = [];
  private listeners = new Map<
    string,
    Array<(event: { data: unknown }) => void>
  >();

  addEventListener(
    type: string,
    listener: (event: { data: unknown }) => void,
  ): void {
    const rows = this.listeners.get(type) ?? [];
    rows.push(listener);
    this.listeners.set(type, rows);
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data) as Record<string, unknown>);
  }

  close(): void {
    this.readyState = 3;
    this.emit("close");
  }

  open(): void {
    this.readyState = SOCKET_OPEN;
    this.emit("open");
  }

  message(value: unknown): void {
    this.emit("message", {
      data: typeof value === "string" ? value : JSON.stringify(value),
    });
  }

  private emit(
    type: string,
    event: { data: unknown } = { data: undefined },
  ): void {
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
}

class FakeScheduler implements RuntimeScheduler {
  tasks: Array<() => void> = [];
  setTimeout(callback: () => void): unknown {
    this.tasks.push(callback);
    return callback;
  }
  clearTimeout(handle: unknown): void {
    this.tasks = this.tasks.filter((task) => task !== handle);
  }
  runNext(): void {
    this.tasks.shift()?.();
  }
}

function streamFor(
  turnId: string,
  seq: number,
  type = "content",
): Record<string, unknown> {
  return { ...stream(seq, type), turn_id: turnId };
}

function stream(seq: number, type = "content"): Record<string, unknown> {
  return {
    type,
    turn_id: "turn-1",
    session_id: "session-1",
    seq,
    timestamp: seq,
    content: `token-${seq}`,
    metadata: {},
    protocol_version: "2.0",
  };
}

function harness(options: { factoryFailures?: number } = {}) {
  let factoryFailures = options.factoryFailures ?? 0;
  const sockets: FakeSocket[] = [];
  const scheduler = new FakeScheduler();
  const events: Array<{ type?: string; seq?: number }> = [];
  const states: string[] = [];
  const diagnostics: string[] = [];
  const reconciliations: unknown[] = [];
  const client = new TurnRuntimeClient({
    socketFactory: () => {
      if (factoryFailures > 0) {
        factoryFailures -= 1;
        throw new SyntaxError("Invalid URL: wss://secret-host.example/ws");
      }
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket;
    },
    scheduler,
    random: () => 0.5,
    maxBufferedGap: 3,
    replayProbeDelayMs: 5_000,
    onEvent: (event) => events.push(event),
    onStateChange: (state) => states.push(state),
    onDiagnostic: (value) => diagnostics.push(value),
    onReconcile: (cursor) => reconciliations.push(cursor),
  });
  return {
    client,
    diagnostics,
    events,
    reconciliations,
    scheduler,
    sockets,
    states,
  };
}

test("reconnect resumes from the persisted cursor through a different worker", () => {
  const { client, scheduler, sockets, states } = harness();
  client.setResumeCursor("turn-1", 8);
  client.connect();
  sockets[0].open();
  assert.equal(sockets[0].sent[0].type, "resume_from");
  assert.equal(sockets[0].sent[0].seq, 8);

  sockets[0].close();
  assert.equal(states.at(-1), "recovering");
  scheduler.runNext();
  sockets[1].open();
  assert.equal(sockets[1].sent[0].seq, 8);
});

test("a burst of resume probes keeps one pending cursor per turn", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-1", 5);
  client.connect();
  sockets[0].open();
  sockets[0].sent.length = 0;

  // The idle watchdog can probe repeatedly while a turn stays silent. Only
  // the newest cursor still matters once the socket reconnects.
  for (let seq = 6; seq <= 55; seq += 1) {
    client.send({
      type: "resume_from",
      turn_id: "turn-1",
      seq,
      protocol_version: "2.0",
    } as never);
  }
  assert.equal(
    sockets[0].sent.filter((item) => item.type === "resume_from").length,
    50,
  );

  sockets[0].close();
  scheduler.runNext();
  sockets[1].open();
  const resumes = sockets[1].sent.filter(
    (item) => item.type === "resume_from",
  );
  // One automatic resume for the live cursor, one coalesced probe, not 50.
  assert.equal(resumes.length, 2);
  assert.equal(resumes.at(-1)?.seq, 55);
});

test("a check_active_turn active_turn_info response reaches onEvent", () => {
  const { client, events, sockets } = harness();
  client.connect();
  sockets[0].open();

  sockets[0].message({
    type: "active_turn_info",
    turn_id: "turn-1",
    status: "running",
    owner_id: "owner-1",
    protocol_version: "2.0",
  });

  assert.deepEqual(
    events.at(-1),
    {
      type: "active_turn_info",
      turn_id: "turn-1",
      status: "running",
      owner_id: "owner-1",
      protocol_version: "2.0",
    },
  );
  client.stop();
});

test("an active_turn_info response with a turn id dispatches a waiting Stop", async () => {
  const { client, events, sockets } = harness();
  client.connect();
  sockets[0].open();
  client.send({
    type: "start_turn",
    content: "first",
    protocol_version: "2.0",
  } as never);
  // Stop clicked before the turn id is known: held until the envelope arrives.
  const stopping = client.cancelCurrentTurn();
  assert.equal(
    sockets[0].sent.some((item) => item.type === "cancel_turn"),
    false,
  );

  sockets[0].message({
    type: "active_turn_info",
    turn_id: "turn-1",
    status: "running",
    owner_id: "owner-1",
    protocol_version: "2.0",
  });
  const cancel = sockets[0].sent.find((item) => item.type === "cancel_turn");
  assert.ok(cancel, "active_turn_info should dispatch the waiting Stop");
  assert.equal(cancel.turn_id, "turn-1");
  assert.equal(events.some((event) => event.type === "active_turn_info"), true);

  sockets[0].message({
    type: "command_ack",
    protocol_version: "2.0",
    command_id: cancel.command_id,
    command_type: "cancel_turn",
    turn_id: "turn-1",
    accepted: true,
    error_code: "",
    message: "",
  });
  assert.equal(await stopping, true);
  client.stop();
});

test("duplicates are dropped and bounded out-of-order events are restored", () => {
  const { client, events, scheduler, sockets } = harness();
  client.connect();
  sockets[0].open();
  sockets[0].message(stream(2));
  sockets[0].message(stream(1));
  sockets[0].message(stream(1));
  assert.deepEqual(
    events.map((event) => event.seq),
    [1, 2],
  );
  assert.equal(scheduler.tasks.length, 1);
});

test("large sequence gaps request reconciliation instead of emitting", () => {
  const { client, events, reconciliations, sockets } = harness();
  client.setResumeCursor("turn-1", 1);
  client.connect();
  sockets[0].open();
  sockets[0].message(stream(8));
  assert.equal(events.length, 0);
  assert.deepEqual(reconciliations, [{ turnId: "turn-1", afterSeq: 1 }]);
  assert.deepEqual(sockets[0].sent.at(-1), {
    type: "resume_from",
    turn_id: "turn-1",
    seq: 1,
    protocol_version: "2.0",
  });
});

test("a bounded missing frame triggers durable replay and releases buffered done", () => {
  const { client, events, reconciliations, scheduler, sockets } = harness();
  client.connect();
  sockets[0].open();
  sockets[0].message(stream(1));
  sockets[0].message(stream(3, "done"));

  assert.deepEqual(
    events.map((event) => event.seq),
    [1],
  );
  scheduler.runNext();
  assert.deepEqual(reconciliations, [{ turnId: "turn-1", afterSeq: 1 }]);
  assert.equal(sockets[0].sent.at(-1)?.type, "resume_from");
  assert.equal(sockets[0].sent.at(-1)?.seq, 1);

  sockets[0].message(stream(2, "stage_end"));
  assert.deepEqual(
    events.map((event) => event.seq),
    [1, 2, 3],
  );
  assert.equal(events.at(-1)?.type, "done");
  assert.equal(scheduler.tasks.length, 0);
});

test("an idle non-terminal stream probes durable replay for a missed done", () => {
  const { client, events, reconciliations, scheduler, sockets } = harness();
  client.connect();
  sockets[0].open();
  sockets[0].message(stream(1));

  assert.equal(scheduler.tasks.length, 1);
  scheduler.runNext();
  assert.deepEqual(reconciliations, [{ turnId: "turn-1", afterSeq: 1 }]);
  assert.equal(sockets[0].sent.at(-1)?.type, "resume_from");

  sockets[0].message(stream(2, "done"));
  assert.deepEqual(
    events.map((event) => event.type),
    ["content", "done"],
  );
  assert.equal(scheduler.tasks.length, 0);
});

test("a stale React resume cursor cannot rewind the live transport", () => {
  const { client } = harness();
  client.setResumeCursor("turn-1", 8);
  client.setResumeCursor("turn-1", 3);
  assert.deepEqual(client.cursor, { turnId: "turn-1", afterSeq: 8 });

  client.setResumeCursor("turn-2", 0);
  assert.deepEqual(client.cursor, { turnId: "turn-2", afterSeq: 0 });
});

test("heartbeats and invalid or future frames never become chat events", () => {
  const { client, diagnostics, events, sockets } = harness();
  client.connect();
  sockets[0].open();
  sockets[0].message({ type: "pong", protocol_version: "2.0" });
  sockets[0].message({ type: "future", content: "private" });
  sockets[0].message("not json");
  assert.equal(events.length, 0);
  assert.equal(diagnostics.length, 2);
  assert.doesNotMatch(diagnostics.join(" "), /private/);
});

test("mutations survive unrelated events and reconnects until their matching acknowledgement", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-1", 2);
  client.connect();
  sockets[0].open();
  client.cancel(buildCancelTurn("turn-1", "cancel-1"));
  client.send(
    buildSubmitUserReply({
      turnId: "turn-1",
      text: "continue",
      commandId: "reply-1",
    }),
  );
  assert.equal(sockets[0].readyState, SOCKET_OPEN);

  sockets[0].close();
  scheduler.runNext();
  sockets[1].open();
  assert.equal(
    sockets[1].sent.filter((item) => item.type === "submit_user_reply").length,
    1,
  );
  sockets[1].message(stream(3));

  sockets[1].close();
  scheduler.runNext();
  sockets[2].open();
  assert.equal(
    sockets[2].sent.filter((item) => item.type === "submit_user_reply").length,
    1,
  );
  sockets[2].message({
    type: "command_ack",
    command_id: "reply-1",
    command_type: "submit_user_reply",
    accepted: true,
    turn_id: "turn-1",
    error_code: "",
    message: "",
    protocol_version: "2.0",
  });

  sockets[2].close();
  scheduler.runNext();
  sockets[3].open();
  assert.equal(
    sockets[3].sent.filter((item) => item.type === "submit_user_reply").length,
    0,
  );
  assert.equal(
    sockets[3].sent.filter((item) => item.type === "cancel_turn").length,
    1,
  );
  sockets[3].message({
    type: "command_ack",
    command_id: "cancel-1",
    command_type: "cancel_turn",
    accepted: false,
    turn_id: "turn-1",
    error_code: "turn_not_active",
    message: "already terminal",
    protocol_version: "2.0",
  });

  sockets[3].close();
  scheduler.runNext();
  sockets[4].open();
  assert.equal(
    sockets[4].sent.filter((item) => item.type === "cancel_turn").length,
    0,
  );
});

test("a terminal turn does not reconnect or resume after DONE", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-1", 0);
  client.connect();
  sockets[0].open();
  sockets[0].message(stream(1, "content"));
  sockets[0].message(stream(2, "done"));

  sockets[0].close();
  scheduler.runNext();

  assert.equal(sockets.length, 1);
  assert.equal(client.state, "idle");
  client.stop();
});

test("stopping cancels retries and idle hidden sessions do not reconnect", () => {
  const { client, scheduler, sockets } = harness();
  client.connect();
  sockets[0].open();
  client.setPageVisible(false);
  sockets[0].close();
  assert.equal(scheduler.tasks.length, 0);

  client.setPageVisible(true);
  assert.equal(sockets.length, 2);
  client.stop();
  assert.equal(client.state, "stopped");
  assert.equal(scheduler.tasks.length, 0);
});

test("a rejected reply resolves its waiter instead of leaving the card pending", async () => {
  const { client, sockets } = harness();
  client.connect();
  sockets[0].open();

  const verdict = client.sendAwaitingAck(
    buildSubmitUserReply({
      turnId: "turn-1",
      text: "B",
      commandId: "reply-1",
    }),
  );
  sockets[0].message({
    type: "command_ack",
    command_id: "reply-1",
    command_type: "submit_user_reply",
    accepted: false,
    turn_id: "turn-1",
    error_code: "turn_not_waiting_input",
    message: "not awaiting",
    protocol_version: "2.0",
  });

  assert.equal(await verdict, false);
});

test("an accepted reply resolves true", async () => {
  const { client, sockets } = harness();
  client.connect();
  sockets[0].open();

  const verdict = client.sendAwaitingAck(
    buildSubmitUserReply({
      turnId: "turn-1",
      text: "B",
      commandId: "reply-2",
    }),
  );
  sockets[0].message({
    type: "command_ack",
    command_id: "reply-2",
    command_type: "submit_user_reply",
    accepted: true,
    turn_id: "turn-1",
    error_code: "",
    message: "",
    protocol_version: "2.0",
  });

  assert.equal(await verdict, true);
});

test("stopping releases waiters that will never be acknowledged", async () => {
  const { client, sockets } = harness();
  client.connect();
  sockets[0].open();

  const verdict = client.sendAwaitingAck(
    buildSubmitUserReply({
      turnId: "turn-1",
      text: "B",
      commandId: "reply-3",
    }),
  );
  client.stop();

  await assert.rejects(verdict, CommandDeliveryError);
});

test("missing reply ACK times out without a false server rejection or delayed send", async () => {
  const { client, sockets, scheduler } = harness();
  client.connect();
  const verdict = client.sendAwaitingAck(
    buildSubmitUserReply({ turnId: "turn-1", text: "B", commandId: "unconfirmed" }),
  );
  const rejected = assert.rejects(verdict, CommandDeliveryError);
  scheduler.runNext();
  await rejected;
  sockets[0].open();
  assert.equal(sockets[0].sent.some((item) => item.type === "submit_user_reply"), false);
  client.stop();
  assert.equal(scheduler.tasks.length, 0);
});


test("acknowledged commands get a generated command_id when crypto.randomUUID is unavailable", () => {
  const original = globalThis.crypto?.randomUUID;
  const cryptoObject = globalThis.crypto as {
    randomUUID?: typeof globalThis.crypto.randomUUID;
  };
  if (cryptoObject) cryptoObject.randomUUID = undefined;
  try {
    const { client, sockets } = harness();
    client.connect();
    sockets[0].open();
    client.send(
      buildSubmitUserReply({
        turnId: "turn-1",
        text: "A",
        answers: [{ questionId: "q", text: "B" }],
      }),
    );
    const sent = sockets[0].sent.find(
      (item) => item.type === "submit_user_reply",
    ) as Record<string, unknown>;
    assert.ok(sent, "submit_user_reply should be sent");
    assert.match(
      String(sent.command_id),
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
  } finally {
    if (cryptoObject) cryptoObject.randomUUID = original;
  }
});

test("Stop after dispatch waits for admission and keeps terminal frames fenced until teardown ACK", async () => {
  const { client, events, sockets } = harness();
  client.connect();
  sockets[0].open();
  client.send({
    type: "start_turn",
    content: "first",
    protocol_version: "2.0",
  } as never);
  const stopping = client.cancelCurrentTurn();
  assert.equal(sockets[0].readyState, SOCKET_OPEN);
  assert.equal(
    sockets[0].sent.filter((x) => x.type === "cancel_turn").length,
    0,
  );
  sockets[0].message(stream(1, "session"));
  const cancel = sockets[0].sent.find((x) => x.type === "cancel_turn")!;
  assert.equal(cancel.turn_id, "turn-1");
  sockets[0].message({
    ...stream(2, "error"),
    metadata: { turn_terminal: true, status: "cancelled" },
  });
  sockets[0].message({
    ...stream(3, "done"),
    metadata: { status: "cancelled" },
  });
  assert.deepEqual(
    events.map((x) => x.type),
    ["session"],
  );
  sockets[0].message({
    type: "command_ack",
    protocol_version: "2.0",
    command_id: cancel.command_id,
    command_type: "cancel_turn",
    turn_id: "turn-1",
    accepted: true,
    error_code: "",
    message: "",
  });
  assert.equal(await stopping, true);
  assert.deepEqual(
    events.map((x) => x.type),
    ["session", "command_ack", "error", "done"],
  );
  client.stop();
});

test("a refused Stop releases the terminal frame it was fencing", async () => {
  const { client, events, sockets } = harness();
  client.connect();
  sockets[0].open();
  client.send({
    type: "start_turn",
    content: "first",
    protocol_version: "2.0",
  } as never);
  const stopping = client.cancelCurrentTurn();
  sockets[0].message(stream(1, "session"));
  const cancel = sockets[0].sent.find((x) => x.type === "cancel_turn")!;
  sockets[0].message({
    ...stream(2, "done"),
    metadata: { turn_terminal: true, status: "completed" },
  });
  assert.equal(
    events.some((x) => x.type === "done"),
    false,
  );
  sockets[0].message({
    type: "command_ack",
    protocol_version: "2.0",
    command_id: cancel.command_id,
    command_type: "cancel_turn",
    turn_id: "turn-1",
    accepted: false,
    error_code: "turn_not_active",
    message: "already terminal",
  });
  assert.equal(await stopping, false);
  assert.equal(
    events.some((x) => x.type === "done"),
    true,
  );
  client.stop();
});

test("a refused start is not replayed on the next reconnect", async () => {
  const { client, scheduler, sockets } = harness();
  client.connect();
  sockets[0].open();
  client.send({
    type: "start_turn",
    content: "busy",
    protocol_version: "2.0",
  } as never);
  assert.equal(
    sockets[0].sent.filter((item) => item.type === "start_turn").length,
    1,
  );

  sockets[0].message({
    type: "protocol_error",
    protocol_version: "2.0",
    error_code: "start_turn_rejected",
    message: "session busy",
    retryable: false,
    session_id: "session-1",
    turn_id: "",
  });
  sockets[0].close();
  scheduler.runNext();
  sockets[1].open();

  assert.equal(
    sockets[1].sent.filter((item) => item.type === "start_turn").length,
    0,
  );
  client.stop();
});

test("Stop of an undispatched start removes it without creating a backend turn", async () => {
  const { client, sockets } = harness();
  client.connect();
  client.send({
    type: "start_turn",
    content: "never sent",
    protocol_version: "2.0",
  } as never);
  assert.equal(await client.cancelCurrentTurn(), true);
  sockets[0].open();
  assert.equal(
    sockets[0].sent.filter((x) => x.type === "start_turn").length,
    0,
  );
  client.stop();
});

test("a Stop that timed out stops fencing terminal state and can be retried", async () => {
  const { client, events, scheduler, sockets } = harness();
  client.setResumeCursor("turn-1", 0);
  client.connect();
  sockets[0].open();
  const first = client.cancelCurrentTurn();
  assert.equal(client.cancelCurrentTurn(), first);
  const rejected = assert.rejects(first, CommandDeliveryError);
  scheduler.runNext();
  await rejected;
  sockets[0].message({
    ...stream(1, "done"),
    metadata: { status: "cancelled" },
  });
  // We could not confirm the Stop, so the turn may still be alive. A DONE
  // that arrives now must reach the UI instead of being fenced forever.
  assert.equal(
    events.some((x) => x.type === "done"),
    true,
  );
  const retry = client.cancelCurrentTurn();
  const cancel = sockets[0].sent
    .filter((x) => x.type === "cancel_turn")
    .at(-1)!;
  sockets[0].message({
    type: "command_ack",
    protocol_version: "2.0",
    command_id: cancel.command_id,
    command_type: "cancel_turn",
    turn_id: "turn-1",
    accepted: true,
    error_code: "",
    message: "",
  });
  assert.equal(await retry, true);
  assert.equal(
    events.some((x) => x.type === "done"),
    true,
  );
  client.stop();
});

test("a synchronous socketFactory failure schedules the reconnect backoff with a generic diagnostic", () => {
  const { client, diagnostics, scheduler } = harness({
    factoryFailures: Infinity,
  });

  assert.doesNotThrow(() => client.connect());
  assert.equal(client.state, "connecting");
  assert.equal(scheduler.tasks.length, 1);
  assert.equal(diagnostics.length, 1);
  assert.doesNotMatch(
    diagnostics.join(" "),
    /secret-host|wss:|Invalid URL|SyntaxError/,
  );
});

test("a transient factory failure recovers with the active cursor and flushes the queued durable command once", () => {
  const { client, scheduler, sockets, states } = harness({
    factoryFailures: 1,
  });

  client.setResumeCursor("turn-1", 5);
  client.send(
    buildSubmitUserReply({
      turnId: "turn-1",
      text: "continue",
      commandId: "reply-1",
    }),
  );
  client.connect();
  assert.equal(states.at(-1), "recovering");
  assert.equal(scheduler.tasks.length, 1);
  assert.equal(sockets.length, 0);

  scheduler.runNext();
  assert.equal(sockets.length, 1);
  sockets[0].open();
  assert.deepEqual(sockets[0].sent[0], {
    type: "resume_from",
    turn_id: "turn-1",
    seq: 5,
    protocol_version: "2.0",
  });
  assert.equal(
    sockets[0].sent.filter((item) => item.type === "submit_user_reply").length,
    1,
  );
  assert.equal(client.state, "connected");
  assert.deepEqual(client.cursor, { turnId: "turn-1", afterSeq: 5 });
});

test("persistent factory failures without an active turn exhaust the five-attempt policy into idle", () => {
  const { client, diagnostics, scheduler } = harness({
    factoryFailures: Infinity,
  });

  client.connect();
  let guard = 0;
  while (scheduler.tasks.length > 0 && guard < 50) {
    guard += 1;
    scheduler.runNext();
  }
  assert.ok(guard < 50);
  assert.equal(client.state, "idle");
  assert.equal(scheduler.tasks.length, 0);
  assert.equal(diagnostics.length, 6);
  assert.doesNotMatch(
    diagnostics.join(" "),
    /secret-host|wss:|Invalid URL|SyntaxError/,
  );
});

test("stopping cancels a scheduled factory-failure recovery", () => {
  const { client, scheduler } = harness({ factoryFailures: Infinity });

  client.setResumeCursor("turn-1", 3);
  client.connect();
  assert.equal(client.state, "recovering");
  assert.equal(scheduler.tasks.length, 1);

  client.stop();
  assert.equal(client.state, "stopped");
  assert.equal(scheduler.tasks.length, 0);
});

test("a late session_meta from the previous turn does not rewind the cursor", () => {
  const { client, events, scheduler, sockets } = harness();
  client.setResumeCursor("turn-A", 0);
  client.connect();
  sockets[0].open();
  sockets[0].sent.length = 0;

  sockets[0].message(streamFor("turn-B", 1, "session"));
  sockets[0].message(streamFor("turn-B", 2, "content"));
  sockets[0].message(streamFor("turn-A", 3, "session_meta"));
  for (let attempt = 0; attempt < 3; attempt += 1) scheduler.runNext();

  assert.equal(
    events.some((event) => event.type === "session_meta"),
    true,
  );
  assert.equal(
    sockets[0].sent.filter(
      (item) => item.type === "resume_from" && item.turn_id === "turn-A",
    ).length,
    0,
  );
  client.stop();
});

test("a null resume cursor does not replay the next start_turn", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-A", 120);
  client.setResumeCursor(null, 120);
  client.connect();
  sockets[0].open();
  client.send({
    type: "start_turn",
    content: "next",
    protocol_version: "2.0",
  } as never);
  sockets[0].message({
    ...stream(1, "session"),
    turn_id: "turn-B",
  });
  sockets[0].close();
  scheduler.runNext();
  sockets[1].open();

  assert.equal(
    sockets[1].sent.filter((item) => item.type === "start_turn").length,
    0,
  );
  client.stop();
});

test("an active turn stops reconnecting after repeated handshake failures", () => {
  const { client, scheduler } = harness({ factoryFailures: Infinity });
  client.setResumeCursor("turn-1", 0);
  client.connect();

  for (let attempt = 0; attempt < 20; attempt += 1) scheduler.runNext();

  assert.equal(client.state, "idle");
});

test("a malformed frame cannot reset the failed connection streak", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-1", 0);
  client.connect();
  for (let i = 0; i < 12 && sockets[i]; i++) {
    sockets[i].open();
    sockets[i].message("not-json");
    sockets[i].close();
    scheduler.runNext();
  }
  assert.equal(sockets.length, 8);
  assert.equal(client.state, "idle");
  client.manualRetry();
  sockets[8].open();
  assert.equal(sockets[8].sent[0].turn_id, "turn-1");
  client.stop();
});

for (const type of ["message", "start_turn", "regenerate"]) {
  test(`a rejected ${type} is settled once even if validation precedes admission`, async () => {
    const { client, events, scheduler, sockets } = harness();
    client.connect();
    sockets[0].open();
    client.send({ type, content: "first", protocol_version: "2.0" } as never);
    const stop = client.cancelCurrentTurn();
    sockets[0].message({
      type: "protocol_error",
      protocol_version: "2.0",
      error_code: type === "message" ? "start_turn_rejected" : "invalid_command",
      message: "refused",
      retryable: false,
      turn_id: "",
    });
    assert.equal(await stop, true);
    assert.equal(
      (events[0] as { error_code: string }).error_code,
      type === "regenerate" ? "regenerate_rejected" : "start_turn_rejected",
    );
    sockets[0].close();
    scheduler.runNext();
    sockets[1].open();
    assert.equal(sockets[1].sent.length, 0);
    client.stop();
  });
}

test("a command validation failure on a live turn does not settle the turn", () => {
  const { client, events, sockets } = harness();
  client.setResumeCursor("turn-1", 1);
  client.connect();
  sockets[0].open();
  sockets[0].message({
    type: "protocol_error",
    protocol_version: "2.0",
    error_code: "invalid_command",
    message: "bad command",
    retryable: false,
    turn_id: "",
  });
  assert.equal((events[0] as { error_code: string }).error_code, "invalid_command");
  sockets[0].message(stream(2, "content"));
  assert.equal(events.at(-1)?.type, "content");
  client.stop();
});

test("a reused socket starts a new turn without the previous ACK threshold", () => {
  const { client, scheduler, sockets } = harness();
  client.setResumeCursor("turn-A", 120);
  client.connect();
  sockets[0].open();
  sockets[0].message(streamFor("turn-A", 121, "done"));
  client.send({ type: "start_turn", content: "next", protocol_version: "2.0" } as never);
  sockets[0].message(streamFor("turn-A", 122, "session_meta"));
  assert.equal(client.cursor.turnId, null);
  sockets[0].message(streamFor("turn-B", 1, "session"));
  sockets[0].close();
  scheduler.runNext();
  sockets[1].open();
  assert.deepEqual(sockets[1].sent.map((item) => item.type), ["resume_from"]);
  assert.equal(sockets[1].sent[0].turn_id, "turn-B");
  client.stop();
});
