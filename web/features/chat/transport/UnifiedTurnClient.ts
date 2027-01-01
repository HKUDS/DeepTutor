import { CHATGPT_PLAN_LOGIN_REQUIRED } from "@/lib/chatgpt-plan";
import type {
  ClientCommand,
  ServerEvent,
} from "@/contracts/generated/turn-protocol";

import {
  NO_LLM_ACCESS,
  type ChatMessage,
  type StreamEvent,
  type StreamEventType,
} from "../model/protocol";
import {
  TurnRuntimeClient,
  type RuntimeConnectionState,
} from "./TurnRuntimeClient";

const STREAM_TYPES = new Set<StreamEventType>([
  "stage_start",
  "stage_end",
  "thinking",
  "observation",
  "content",
  "tool_call",
  "tool_result",
  "progress",
  "sources",
  "result",
  "error",
  "session",
  "session_meta",
  "wait_for_input",
  "done",
]);

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : {};
}

function toStreamEvent(event: ServerEvent): StreamEvent | null {
  const raw = event as unknown as Record<string, unknown>;
  const type = raw.type;
  if (event.type === "protocol_error") {
    // Admission failures have no turn stream and therefore no DONE event.
    // Translate them for the chat reducer instead of leaving STREAM_START
    // pending forever. A failed subscription can still recover its live turn.
    // Only admission failures make the turn terminal. A bad command, JSON,
    // protocol version or message type is a command-level error: the live
    // turn keeps running on the backend and must keep its stream open.
    const terminal = new Set([
      "start_turn_rejected", NO_LLM_ACCESS, "regenerate_rejected",
    ]).has(event.error_code);
    return {
      type: "error",
      source: "transport",
      stage: "",
      content: event.message,
      session_id: event.session_id || undefined,
      turn_id: event.turn_id || undefined,
      timestamp: Date.now() / 1000,
      metadata: {
        reason: event.error_code,
        ...(event.rejection_reason === CHATGPT_PLAN_LOGIN_REQUIRED
          ? { error_code: event.rejection_reason } : {}),
        retryable: event.retryable,
        turn_terminal: terminal,
        ...(terminal ? { status: "failed" } : {}),
      },
    };
  }
  if (typeof type !== "string" || !STREAM_TYPES.has(type as StreamEventType))
    return null;
  return {
    type: type as StreamEventType,
    source: typeof raw.source === "string" ? raw.source : "",
    stage: typeof raw.stage === "string" ? raw.stage : "",
    content: typeof raw.content === "string" ? raw.content : "",
    metadata: asRecord(raw.metadata),
    session_id: typeof raw.session_id === "string" ? raw.session_id : undefined,
    turn_id: typeof raw.turn_id === "string" ? raw.turn_id : undefined,
    seq: typeof raw.seq === "number" ? raw.seq : undefined,
    timestamp:
      typeof raw.timestamp === "number" ? raw.timestamp : Date.now() / 1000,
  };
}

type OutboundTurnCommand = ChatMessage | ClientCommand;

function command(message: OutboundTurnCommand): ClientCommand {
  if ("protocol_version" in message && message.protocol_version === "2.0") {
    return message as ClientCommand;
  }
  return { ...message, protocol_version: "2.0" } as ClientCommand;
}

/** Transitional surface API backed entirely by the validated v2 runtime. */
export class UnifiedTurnClient {
  private readonly runtime: TurnRuntimeClient;
  private connectionState: RuntimeConnectionState = "idle";
  private closeNotified = false;
  private readonly retryAfterRecovery = () => {
    if (!this.connected) this.runtime.manualRetry();
  };

  constructor(
    onEvent: (event: StreamEvent) => void,
    onClose?: () => void,
    options: { abandonUnconfirmedStarts?: boolean } = {},
  ) {
    this.runtime = new TurnRuntimeClient({
      ...options,
      onEvent(event) {
        const streamEvent = toStreamEvent(event);
        if (streamEvent) onEvent(streamEvent);
      },
      onStateChange: (state) => {
        this.connectionState = state;
        if (state === "idle" && !this.closeNotified) {
          this.closeNotified = true;
          onClose?.();
        }
        if (state === "connected") this.closeNotified = false;
      },
    });
  }

  get connected(): boolean {
    return this.connectionState === "connected";
  }

  setResumeState(turnId: string | null, seq: number): void {
    this.runtime.setResumeCursor(turnId, seq);
  }

  connect(): void {
    if (typeof window !== "undefined") {
      window.addEventListener("deeptutor:runtime-recovered", this.retryAfterRecovery);
    }
    this.runtime.connect();
  }

  send(message: OutboundTurnCommand): void {
    this.runtime.send(command(message));
  }

  /** Send, and resolve with whether the server accepted the command. */
  sendAwaitingAck(message: OutboundTurnCommand): Promise<boolean> {
    return this.runtime.sendAwaitingAck(command(message));
  }

  cancelCurrentTurn(): Promise<boolean> {
    return this.runtime.cancelCurrentTurn();
  }

  disconnect(): void {
    if (typeof window !== "undefined") {
      window.removeEventListener("deeptutor:runtime-recovered", this.retryAfterRecovery);
    }
    this.runtime.stop();
    this.runtime.setResumeCursor(null, 0);
    this.connectionState = "stopped";
  }
}
