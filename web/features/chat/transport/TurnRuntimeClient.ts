import type {
  ClientCommand,
  ServerEvent,
  StreamEvent,
} from "@/contracts/generated/turn-protocol";
import {
  buildPing,
  buildCancelTurn,
  buildResumeTurn,
  newCommandId,
} from "@/contracts/parse/turn-command";
import { parseTurnEvent } from "@/contracts/parse/turn-event";
import { scopedUrl } from "@/lib/workspace-scope";
import { NO_LLM_ACCESS } from "../model/protocol";

import {
  browserSocketFactory,
  SOCKET_CONNECTING,
  SOCKET_OPEN,
  type TurnSocket,
  type TurnSocketFactory,
} from "./socket";
import { reconnectDelay, shouldReconnect } from "./reconnect-policy";
import { CommandDeliveryError } from "./command-delivery";

export type RuntimeConnectionState =
  | "idle"
  | "connecting"
  | "connected"
  | "recovering"
  | "stopped";

export interface RuntimeScheduler {
  setTimeout(callback: () => void, delay: number): unknown;
  clearTimeout(handle: unknown): void;
}

export interface TurnRuntimeClientOptions {
  url?: string;
  socketFactory?: TurnSocketFactory;
  scheduler?: RuntimeScheduler;
  random?: () => number;
  maxBufferedGap?: number;
  replayProbeDelayMs?: number;
  commandAckTimeoutMs?: number;
  onEvent: (event: ServerEvent) => void;
  onStateChange?: (state: RuntimeConnectionState) => void;
  onDiagnostic?: (diagnostic: string) => void;
  onReconcile?: (cursor: { turnId: string; afterSeq: number }) => void;
  /** After a dropped socket, do not repeat a start nothing has answered. The
   *  same submission id joins a live or finished turn, but one that failed or
   *  was stopped meanwhile would run again. The surface must look the turn up
   *  and offer the reader a retry. */
  abandonUnconfirmedStarts?: boolean;
}

interface PendingCommand {
  command: ClientCommand;
  commandId: string | null;
  requiresAck: boolean;
  acknowledgedAfter: number;
  sentGeneration: number;
  /** Settled with the server's verdict, for callers that await one. */
  settle?: (accepted: boolean) => void;
  fail?: (error: Error) => void;
  timeoutHandle?: unknown;
}

const ACKNOWLEDGED_COMMAND_TYPES = new Set([
  "cancel_turn",
  "submit_user_reply",
  "user_input",
]);

const ADMISSION_COMMANDS = new Set(["start_turn", "message", "regenerate"]);

function coalesceKey(command: ClientCommand): string | null {
  const type = command.type;
  if (
    type !== "resume_from" &&
    type !== "subscribe_turn" &&
    type !== "subscribe_session"
  ) {
    return null;
  }
  const record = command as unknown as Record<string, unknown>;
  const target = record.turn_id || record.session_id;
  return typeof target === "string" ? type + target : null;
}
const INVALID_COMMAND_ERRORS = new Set([
  "invalid_command",
  "invalid_json",
  "unsupported_protocol_version",
  "unknown_message_type",
]);

function prepareCommand(command: ClientCommand): {
  command: ClientCommand;
  commandId: string | null;
  requiresAck: boolean;
} {
  const requiresAck =
    typeof command.type === "string" &&
    ACKNOWLEDGED_COMMAND_TYPES.has(command.type);
  if (!requiresAck) return { command, commandId: null, requiresAck: false };
  const record = command as unknown as Record<string, unknown>;
  const existing =
    typeof record.command_id === "string" ? record.command_id.trim() : "";
  const commandId = existing || newCommandId();
  return {
    command: { ...command, command_id: commandId } as ClientCommand,
    commandId,
    requiresAck: true,
  };
}

const defaultScheduler: RuntimeScheduler = {
  setTimeout: (callback, delay) => globalThis.setTimeout(callback, delay),
  clearTimeout: (handle) =>
    globalThis.clearTimeout(handle as ReturnType<typeof setTimeout>),
};

export class TurnRuntimeClient {
  private readonly options: Required<
    Pick<
      TurnRuntimeClientOptions,
      | "url"
      | "socketFactory"
      | "scheduler"
      | "random"
      | "maxBufferedGap"
      | "replayProbeDelayMs"
      | "commandAckTimeoutMs"
    >
  > &
    Omit<
      TurnRuntimeClientOptions,
      | "url"
      | "socketFactory"
      | "scheduler"
      | "random"
      | "maxBufferedGap"
      | "replayProbeDelayMs"
      | "commandAckTimeoutMs"
    >;
  private socket: TurnSocket | null = null;
  private reconnectHandle: unknown = null;
  private replayProbeHandle: unknown = null;
  private reconnectAttempt = 0;
  private generation = 0;
  private stopped = false;
  private pageVisible = true;
  private turnId: string | null = null;
  private lastSeq = 0;
  private buffered = new Map<number, StreamEvent>();
  private pending: PendingCommand[] = [];
  private connectionState: RuntimeConnectionState = "idle";
  private terminalObserved = false;
  private cancellation: {
    promise: Promise<boolean>;
    resolve: (accepted: boolean) => void;
    reject: (error: Error) => void;
    timer: unknown;
    dispatched: boolean;
  } | null = null;
  private stoppingTurn = false;
  private stoppedFrames: ServerEvent[] = [];

  constructor(options: TurnRuntimeClientOptions) {
    this.options = {
      url: scopedUrl("/ws"),
      socketFactory: browserSocketFactory,
      scheduler: defaultScheduler,
      random: Math.random,
      maxBufferedGap: 32,
      replayProbeDelayMs: 5_000,
      commandAckTimeoutMs: 30_000,
      ...options,
    };
  }

  get state(): RuntimeConnectionState {
    return this.connectionState;
  }

  get cursor(): { turnId: string | null; afterSeq: number } {
    return { turnId: this.turnId, afterSeq: this.lastSeq };
  }

  connect(): void {
    if (this.stopped) this.stopped = false;
    if (this.socket && this.socket.readyState <= SOCKET_OPEN) return;
    this.clearReconnect();
    this.setState(this.turnId ? "recovering" : "connecting");
    let socket: TurnSocket;
    try {
      socket = this.options.socketFactory(this.options.url);
    } catch {
      this.socket = null;
      this.clearReplayProbe();
      this.options.onDiagnostic?.(
        "turn socket factory failed; scheduling reconnect",
      );
      this.scheduleReconnect();
      return;
    }
    this.socket = socket;

    socket.addEventListener("open", () => this.handleOpen(socket));
    socket.addEventListener("message", (event) =>
      this.handleMessage(socket, event.data),
    );
    socket.addEventListener("close", () => this.handleClose(socket));
    socket.addEventListener("error", () => {
      if (socket === this.socket)
        this.options.onDiagnostic?.("turn socket error; awaiting close");
    });
  }

  setResumeCursor(turnId: string | null, afterSeq: number): void {
    if (!Number.isInteger(afterSeq) || afterSeq < 0)
      throw new TypeError("afterSeq is invalid");
    const nextTurnId = turnId?.trim() || null;
    if (!nextTurnId || nextTurnId !== this.turnId) {
      this.clearReplayProbe();
      this.turnId = nextTurnId;
      // An empty cursor always starts at zero, even if React still has the
      // previous turn's sequence number.
      this.lastSeq = nextTurnId ? afterSeq : 0;
      this.buffered.clear();
      this.terminalObserved = false;
      return;
    }
    // React state can trail the socket by one render. Never rewind a live
    // transport cursor from that stale snapshot or already-consumed events
    // (including DONE) can be replayed into a new UI state.
    if (afterSeq <= this.lastSeq) return;
    this.lastSeq = afterSeq;
    for (const seq of this.buffered.keys()) {
      if (seq <= afterSeq) this.buffered.delete(seq);
    }
  }

  setPageVisible(visible: boolean): void {
    this.pageVisible = visible;
    if (visible && !this.stopped && !this.socket) this.manualRetry();
  }

  send(command: ClientCommand, options: { durable?: boolean } = {}): void {
    const durable = options.durable ?? command.type !== "ping";
    if (!durable) {
      this.sendNow(command);
      return;
    }
    this.enqueue(command);
  }

  /**
   * Send a command and resolve with the server's verdict on it.
   *
   * A command the server declines — a reply for a turn that is no longer
   * waiting, most often because the backend restarted since the question was
   * asked — is otherwise only a console diagnostic, which leaves whatever UI
   * is waiting on it pending forever. Resolves ``false`` for a rejection and
   * throws a delivery error when no acknowledgement arrives; a command
   * type the protocol never acknowledges resolves ``true`` on dispatch.
   */
  sendAwaitingAck(command: ClientCommand): Promise<boolean> {
    return new Promise<boolean>((resolve, reject) => {
      const prepared = prepareCommand(command);
      const pending: PendingCommand = {
        ...prepared,
        acknowledgedAfter: this.lastSeq,
        sentGeneration: -1,
        settle: resolve,
        fail: reject,
      };
      if (pending.requiresAck) {
        // A live connection can still lose its ACK. Reopen the card without
        // declaring the server's question expired, and don't send a timed-out
        // answer later behind the learner's back (#1648).
        pending.timeoutHandle = this.options.scheduler.setTimeout(() => {
          this.pending = this.pending.filter((item) => item !== pending);
          reject(new CommandDeliveryError());
        }, this.options.commandAckTimeoutMs);
      }
      this.pending.push(pending);
      this.flushPending();
      if (!pending.requiresAck) resolve(true);
    });
  }

  private enqueue(command: ClientCommand): PendingCommand {
    if (this.terminalObserved && ADMISSION_COMMANDS.has(String(command.type))) {
      // BookChat and Whisper can reuse a socket across turns.
      this.setResumeCursor(null, 0);
    }
    const prepared = prepareCommand(command);
    const key = coalesceKey(prepared.command);
    if (key) {
      // The newest cursor wins; an older probe for the same target cannot
      // still be useful once this one is queued.
      this.pending = this.pending.filter(
        (item) => coalesceKey(item.command) !== key,
      );
    }
    const pending: PendingCommand = {
      ...prepared,
      acknowledgedAfter: this.lastSeq,
      sentGeneration: -1,
    };
    this.pending.push(pending);
    this.flushPending();
    return pending;
  }

  private clearCommandTimeout(pending: PendingCommand): void {
    if (pending.timeoutHandle === undefined) return;
    this.options.scheduler.clearTimeout(pending.timeoutHandle);
    pending.timeoutHandle = undefined;
  }

  /** Keep admission and the socket alive until cancellation has released ownership. */
  cancelCurrentTurn(): Promise<boolean> {
    if (this.cancellation) return this.cancellation.promise;
    const starts = this.pending.filter(
      (item) =>
        typeof item.command.type === "string" &&
        ADMISSION_COMMANDS.has(item.command.type),
    );
    if (!this.turnId && !starts.some((item) => item.sentGeneration >= 0)) {
      this.pending = this.pending.filter((item) => !starts.includes(item));
      return Promise.resolve(true);
    }
    this.stoppingTurn = true;
    let resolve!: (accepted: boolean) => void;
    let reject!: (error: Error) => void;
    const promise = new Promise<boolean>((yes, no) => {
      resolve = yes;
      reject = no;
    });
    const flight = {
      promise,
      resolve,
      reject,
      timer: undefined as unknown,
      dispatched: false,
    };
    this.cancellation = flight;
    flight.timer = this.options.scheduler.setTimeout(() => {
      if (this.cancellation !== flight) return;
      this.failCancellation(new CommandDeliveryError());
    }, this.options.commandAckTimeoutMs);
    this.dispatchCancellation();
    return promise;
  }

  /** A Stop we could not confirm must not fence terminal frames forever.
   *  Either the server refused it or the ACK never came; in both cases the
   *  turn keeps running and its next DONE still has to reach the UI. */
  private failCancellation(error: Error): void {
    const flight = this.cancellation;
    if (!flight) return;
    this.options.scheduler.clearTimeout(flight.timer);
    this.cancellation = null;
    this.releaseStoppedFrames();
    flight.reject(error);
  }

  private releaseStoppedFrames(): void {
    this.stoppingTurn = false;
    for (const event of this.stoppedFrames.splice(0))
      this.options.onEvent(event);
  }

  private dispatchCancellation(): void {
    const flight = this.cancellation;
    if (!flight || flight.dispatched || !this.turnId) return;
    flight.dispatched = true;
    void this.sendAwaitingAck(buildCancelTurn(this.turnId)).then(
      (accepted) => {
        if (this.cancellation !== flight) return;
        this.finishCancellation(accepted);
      },
      (error) => {
        if (this.cancellation !== flight) return;
        this.failCancellation(error);
      },
    );
  }

  private finishCancellation(accepted: boolean): void {
    const flight = this.cancellation;
    if (!flight) return;
    this.options.scheduler.clearTimeout(flight.timer);
    this.cancellation = null;
    // Accepted or refused, the fence is over. A refused Stop leaves the turn
    // running; its already-received terminal frames must still be delivered.
    this.releaseStoppedFrames();
    flight.resolve(accepted);
  }

  cancel(command: ClientCommand): void {
    this.send(command);
  }

  ping(): void {
    this.send(buildPing(), { durable: false });
  }

  manualRetry(): void {
    if (this.stopped) return;
    this.reconnectAttempt = 0;
    const previous = this.socket;
    if (previous?.readyState === SOCKET_CONNECTING) return;
    if (previous) {
      // The close must run while this is still the current socket: it is what
      // drops starts that were sent and never answered.
      this.handleClose(previous);
      previous.close();
      this.clearReconnect();
      if (this.connectionState === "idle") return;
    }
    this.connect();
  }

  stop(): void {
    if (this.cancellation) {
      this.options.scheduler.clearTimeout(this.cancellation.timer);
      this.cancellation.reject(new CommandDeliveryError());
      this.cancellation = null;
    }
    this.stoppingTurn = false;
    this.stoppedFrames = [];
    this.stopped = true;
    this.clearReconnect();
    this.clearReplayProbe();
    const socket = this.socket;
    this.socket = null;
    socket?.close(1000, "client stopped");
    // Nobody is left to acknowledge these, so release their waiters rather
    // than leaving the UI that sent them pending forever.
    for (const pending of this.pending) {
      this.clearCommandTimeout(pending);
      pending.fail?.(new CommandDeliveryError());
    }
    this.pending = [];
    this.buffered.clear();
    this.setState("stopped");
  }

  private handleOpen(socket: TurnSocket): void {
    if (socket !== this.socket || this.stopped) return;
    this.generation += 1;
    // Do not reset the retry streak on open alone: a server that accepts then
    // closes immediately (or a rejected handshake) would loop at 250 ms.
    // A received frame proves the connection is healthy and resets it.
    this.setState("connected");
    // A terminal turn has nothing to resume. Reconnecting it would make the
    // server synthesize a second DONE for an already-closed stream.
    if (this.turnId && !this.terminalObserved) {
      this.sendNow(
        buildResumeTurn({ turnId: this.turnId, afterSeq: this.lastSeq }),
      );
    }
    this.flushPending();
  }

  private handleMessage(socket: TurnSocket, raw: unknown): void {
    if (socket !== this.socket || this.stopped) return;
    const parsed = parseTurnEvent(raw);
    if (!parsed.ok) {
      if (parsed.reason !== "heartbeat")
        this.options.onDiagnostic?.(parsed.diagnostic);
      return;
    }
    this.reconnectAttempt = 0;
    const event = parsed.value;
    if (event.type === "command_ack") {
      const remaining: PendingCommand[] = [];
      for (const item of this.pending) {
        if (item.commandId === event.command_id) {
          this.clearCommandTimeout(item);
          item.settle?.(event.accepted);
        } else remaining.push(item);
      }
      this.pending = remaining;
      if (!event.accepted) {
        this.options.onDiagnostic?.(
          `turn command rejected; type=${event.command_type}; code=${event.error_code || "rejected"}`,
        );
      }
      this.options.onEvent(event);
      return;
    }
    if (event.type === "protocol_error") {
      const code = this.settleRejectedAdmission(event.error_code, event.turn_id);
      this.options.onDiagnostic?.(
        `turn protocol error; code=${event.error_code}; retryable=${String(event.retryable)}`,
      );
      this.options.onEvent(code === event.error_code ? event : { ...event, error_code: code });
      return;
    }
    if (event.type === "active_turn_info") {
      if (event.turn_id) this.turnId = event.turn_id;
      this.dispatchCancellation();
      this.options.onEvent(event);
      return;
    }
    if (event.type === "pong") return;
    this.acceptStreamEvent(event as StreamEvent);
  }

  private settleRejectedAdmission(errorCode: string, eventTurnId?: string): string {
    // Schema validation happens before the server knows the turn ID. Only
    // attribute that error to a sent start when there is no live turn.
    const invalidStart = !eventTurnId && !this.turnId && INVALID_COMMAND_ERRORS.has(errorCode);
    const index = this.pending.findIndex((item) => {
      const type = String(item.command.type);
      if (item.sentGeneration < 0 || !ADMISSION_COMMANDS.has(type)) return false;
      if (invalidStart || errorCode === NO_LLM_ACCESS) return true;
      return type === "regenerate"
        ? errorCode === "regenerate_rejected"
        : errorCode === "start_turn_rejected";
    });
    if (index === -1) return errorCode;
    const [rejected] = this.pending.splice(index, 1);
    this.clearCommandTimeout(rejected);
    rejected.fail?.(new CommandDeliveryError());
    if (!this.turnId) this.finishCancellation(true);
    if (!invalidStart) return errorCode;
    return rejected.command.type === "regenerate" ? "regenerate_rejected" : "start_turn_rejected";
  }

  private acceptStreamEvent(event: StreamEvent): void {
    const eventTurnId = event.turn_id?.trim() || null;
    // A closed turn can still publish its title/mastery metadata after the
    // next turn started on a client reused across turns (BookChat, Whisper).
    // Deliver it, but do not move the cursor or replay the old stream.
    if (
      event.type === "session_meta" &&
      eventTurnId &&
      eventTurnId !== this.turnId &&
      (this.turnId || this.pending.some((item) => ADMISSION_COMMANDS.has(String(item.command.type))))
    ) {
      this.options.onEvent(event);
      return;
    }
    if (eventTurnId && eventTurnId !== this.turnId) {
      this.clearReplayProbe();
      this.turnId = eventTurnId;
      this.lastSeq = 0;
      this.buffered.clear();
      this.terminalObserved = false;
    }
    const seq = event.seq ?? 0;
    if (seq <= this.lastSeq) return;
    const gap = seq - this.lastSeq;
    if (gap > 1) {
      if (gap <= this.options.maxBufferedGap) {
        this.buffered.set(seq, event);
        // WebSockets preserve frame order, so a bounded gap is normally a
        // dropped/rejected frame rather than harmless reordering. Give an
        // in-flight predecessor one tick to arrive, then replay the durable
        // suffix instead of buffering DONE forever.
        this.scheduleReplayProbe(
          Math.min(250, this.options.replayProbeDelayMs),
        );
      } else if (this.turnId) {
        this.options.onDiagnostic?.(
          `turn event gap exceeded buffer; after_seq=${this.lastSeq}`,
        );
        this.requestReplay();
      }
      return;
    }

    this.emitInOrder(event);
    let next = this.buffered.get(this.lastSeq + 1);
    while (next) {
      this.buffered.delete(this.lastSeq + 1);
      this.emitInOrder(next);
      next = this.buffered.get(this.lastSeq + 1);
    }
  }

  private emitInOrder(event: StreamEvent): void {
    this.lastSeq = event.seq ?? this.lastSeq;
    this.pending = this.pending.filter(
      (item) => item.requiresAck || this.lastSeq <= item.acknowledgedAfter,
    );
    if (event.type === "done") {
      this.terminalObserved = true;
      this.clearReplayProbe();
    }
    this.dispatchCancellation();
    if (
      this.stoppingTurn &&
      (event.type === "done" ||
        (event.type === "error" && event.metadata?.turn_terminal === true))
    ) {
      this.stoppedFrames.push(event);
    } else this.options.onEvent(event);
    if (event.type === "done") return;
    if (!this.terminalObserved) this.scheduleReplayProbe();
  }

  private handleClose(socket: TurnSocket): void {
    if (socket !== this.socket) return;
    this.socket = null;
    this.clearReplayProbe();
    if (this.stopped) return;
    if (this.abandonUnconfirmedStarts() && !this.turnId) {
      // It may be running, finished, or never have arrived. Only the reader,
      // after a look at the server's transcript, may start it again.
      this.failCancellation(new CommandDeliveryError());
      this.setState("idle");
      return;
    }
    if (this.terminalObserved) {
      // Post-DONE grace socket: keep it for session_meta while it lives, but
      // do not reopen a terminal stream after a network flap.
      this.setState("idle");
      return;
    }
    this.setState(this.turnId ? "recovering" : "connecting");
    this.scheduleReconnect();
  }

  private abandonUnconfirmedStarts(): boolean {
    if (!this.options.abandonUnconfirmedStarts) return false;
    const kept = this.pending.filter((item) =>
      item.sentGeneration < 0 ||
      !ADMISSION_COMMANDS.has(String(item.command.type)));
    const abandoned = kept.length < this.pending.length;
    this.pending = kept;
    return abandoned;
  }

  private scheduleReconnect(): void {
    if (
      !shouldReconnect({
        attempt: this.reconnectAttempt,
        activeTurnId: this.turnId,
        pageVisible: this.pageVisible,
      })
    ) {
      this.setState("idle");
      return;
    }
    const delay = reconnectDelay(this.reconnectAttempt, this.options.random);
    this.reconnectAttempt += 1;
    this.reconnectHandle = this.options.scheduler.setTimeout(() => {
      this.reconnectHandle = null;
      this.connect();
    }, delay);
  }

  private flushPending(): void {
    if (!this.socket || this.socket.readyState !== SOCKET_OPEN) return;
    for (const pending of this.pending) {
      if (pending.sentGeneration === this.generation) continue;
      this.sendNow(pending.command);
      pending.sentGeneration = this.generation;
    }
  }

  private sendNow(command: ClientCommand): void {
    if (!this.socket || this.socket.readyState !== SOCKET_OPEN) return;
    this.socket.send(JSON.stringify(command));
  }

  private clearReconnect(): void {
    if (this.reconnectHandle === null) return;
    this.options.scheduler.clearTimeout(this.reconnectHandle);
    this.reconnectHandle = null;
  }

  private scheduleReplayProbe(delay = this.options.replayProbeDelayMs): void {
    if (!this.turnId || this.terminalObserved || this.stopped) return;
    this.clearReplayProbe();
    this.replayProbeHandle = this.options.scheduler.setTimeout(() => {
      this.replayProbeHandle = null;
      this.requestReplay();
    }, delay);
  }

  private requestReplay(): void {
    if (!this.turnId || this.terminalObserved || this.stopped) return;
    const cursor = { turnId: this.turnId, afterSeq: this.lastSeq };
    this.options.onReconcile?.(cursor);
    this.sendNow(buildResumeTurn(cursor));
  }

  private clearReplayProbe(): void {
    if (this.replayProbeHandle === null) return;
    this.options.scheduler.clearTimeout(this.replayProbeHandle);
    this.replayProbeHandle = null;
  }

  private setState(state: RuntimeConnectionState): void {
    if (this.connectionState === state) return;
    this.connectionState = state;
    this.options.onStateChange?.(state);
  }
}
