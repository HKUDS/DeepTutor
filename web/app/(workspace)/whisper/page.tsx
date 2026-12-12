"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Ear, Loader2 } from "lucide-react";
import WhisperComposer from "@/components/whisper/WhisperComposer";
import WhisperMessageList from "@/components/whisper/WhisperMessageList";
import WhisperRoomChip from "@/components/whisper/WhisperRoomChip";
import { useCapabilityFilter } from "@/features/capabilities/useCapabilityCatalog";
import { capabilityAvailability } from "@/features/capabilities/availability";
import {
  SUBMIT_CONNECT_RETRY_INTERVAL_MS,
  SUBMIT_CONNECT_RETRY_LIMIT,
} from "@/lib/send-retry";
import type {
  StartTurnMessage,
  StreamEvent,
} from "@/features/chat/model/protocol";
import { UnifiedTurnClient } from "@/features/chat/transport/UnifiedTurnClient";
import {
  filterMessagesForSeat,
  looksLikeCrisisRedirect,
  looksLikeTraineeCrisisSummary,
  parseRoomIdFromContent,
  type WhisperMessage,
  type WhisperSeat,
} from "@/lib/whisper-transcript";

import { randomUuid } from "@/lib/random-uuid";

function looksLikeRoomEnded(text: string): boolean {
  const t = (text || "").toLowerCase();
  return (
    t.includes("whisper room has ended") ||
    t.includes("房间已结束") ||
    t.includes("room has ended")
  );
}

export default function WhisperPage() {
  const { t } = useTranslation();
  const [seat, setSeat] = useState<WhisperSeat>("visitor");
  const [roomId, setRoomId] = useState<string | null>(null);
  const [messages, setMessages] = useState<WhisperMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [crisisHit, setCrisisHit] = useState(false);
  const [roomClosed, setRoomClosed] = useState(false);
  const [draft, setDraft] = useState("");
  const [dtSessionId, setDtSessionId] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [everConnected, setEverConnected] = useState(false);

  const clientRef = useRef<UnifiedTurnClient | null>(null);
  const seatRef = useRef<WhisperSeat>(seat);
  const roomIdRef = useRef<string | null>(roomId);
  const sessionBySeatRef = useRef<Record<WhisperSeat, string | null>>({
    visitor: null,
    trainee: null,
  });
  const retryTimersRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());
  const scrollerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    seatRef.current = seat;
  }, [seat]);

  useEffect(() => {
    roomIdRef.current = roomId;
  }, [roomId]);

  const handleEvent = useCallback((event: StreamEvent) => {
    if (event.type === "session" || event.type === "session_meta") {
      const metadata = (event.metadata || {}) as Record<string, unknown>;
      const sessionId =
        typeof metadata.session_id === "string"
          ? metadata.session_id
          : typeof event.session_id === "string"
            ? event.session_id
            : "";
      if (sessionId) {
        sessionBySeatRef.current[seatRef.current] = sessionId;
        setDtSessionId(sessionId);
      }
      return;
    }

    if (event.type === "done") {
      setBusy(false);
      setConnected(true);
      return;
    }

    if (event.type === "error") {
      // Protocol-level errors keep the turn alive; only a terminal error ends it.
      if (event.metadata.turn_terminal === false) return;
      const text = event.content || "Something went wrong.";
      setMessages((prev) => [
        ...prev,
        {
          id: randomUuid(),
          role: "system",
          text,
          stage: event.stage,
          source: event.source,
        },
      ]);
      setBusy(false);
      return;
    }

    if (event.type !== "content" || !event.content) return;

    const text = event.content;
    setMessages((prev) => [
      ...prev,
      {
        id: randomUuid(),
        role: "assistant",
        text,
        stage: event.stage || undefined,
        source: event.source || undefined,
      },
    ]);

    // Visitor first-turn ack streams room_id=…; parse whenever unset so a
    // mid-flight seat switch still auto-attaches the trainee seat.
    if (!roomIdRef.current) {
      const parsed = parseRoomIdFromContent(text);
      if (parsed) setRoomId(parsed);
    }

    if (looksLikeCrisisRedirect(text) || looksLikeTraineeCrisisSummary(text)) {
      setCrisisHit(true);
      setRoomClosed(true);
    }
    if (looksLikeRoomEnded(text)) {
      setRoomClosed(true);
    }
  }, []);

  useEffect(() => {
    const client = new UnifiedTurnClient(handleEvent, () => {
      setBusy(false);
      setConnected(false);
    });
    clientRef.current = client;
    // No reset needed here: `connected` starts false and the client's onClose
    // above owns clearing it. Setting it synchronously in the effect only
    // cascaded a render.
    client.connect();

    // Poll the adapter state until the validated v2 runtime is connected.
    const poll = window.setInterval(() => {
      if (client.connected) {
        setConnected(true);
        setEverConnected(true);
        window.clearInterval(poll);
      }
    }, 100);
    const giveUp = window.setTimeout(() => window.clearInterval(poll), 15_000);

    const retryTimers = retryTimersRef.current;
    return () => {
      window.clearInterval(poll);
      window.clearTimeout(giveUp);
      retryTimers.forEach((timer) => clearTimeout(timer));
      retryTimers.clear();
      client.disconnect();
      clientRef.current = null;
    };
  }, [handleEvent]);

  useEffect(() => {
    if (scrollerRef.current) {
      scrollerRef.current.scrollTop = scrollerRef.current.scrollHeight;
    }
  }, [messages, seat]);

  const visibleMessages = useMemo(
    () => filterMessagesForSeat(messages, seat),
    [messages, seat],
  );

  const traineeNeedsRoom = seat === "trainee" && !roomId;
  const roomLocked = crisisHit || roomClosed;
  // Typing stays available during busy / trainee-without-room; only Send locks.
  const inputDisabled = roomLocked;
  const capabilityFilter = useCapabilityFilter();
  const capability = seat === "visitor" ? "whisper_visitor" : "whisper_trainee";
  const availability = capabilityAvailability(capabilityFilter, capability);
  const sendBlocked =
    availability !== "available" || busy || roomLocked || traineeNeedsRoom;

  function sendWithRetry(payload: StartTurnMessage, attempt = 0) {
    const client = clientRef.current;
    if (!client) return;
    if (client.connected) {
      client.send(payload);
      setConnected(true);
      setEverConnected(true);
      return;
    }
    if (attempt >= SUBMIT_CONNECT_RETRY_LIMIT) {
      setBusy(false);
      setMessages((prev) => [
        ...prev,
        {
          id: randomUuid(),
          role: "system",
          text: "Connection failed. Please try again.",
        },
      ]);
      return;
    }
    const timer = setTimeout(() => {
      retryTimersRef.current.delete(timer);
      sendWithRetry(payload, attempt + 1);
    }, SUBMIT_CONNECT_RETRY_INTERVAL_MS);
    retryTimersRef.current.add(timer);
  }

  function startTurn(content: string, options?: { hideOptimistic?: boolean }) {
    const text = content.trim();
    if (!text || sendBlocked) return;

    if (!options?.hideOptimistic) {
      setMessages((prev) => [
        ...prev,
        {
          id: randomUuid(),
          role: "user",
          text,
          localSeat: seat,
        },
      ]);
    }

    setDraft("");
    setBusy(true);

    // If the turn never emits done/error (WS drop mid-flight), unlock Send.
    const busyWatchdog = setTimeout(() => {
      retryTimersRef.current.delete(busyWatchdog);
      setBusy(false);
    }, 120_000);
    retryTimersRef.current.add(busyWatchdog);

    const payload: StartTurnMessage = {
      type: "start_turn",
      content: text,
      capability,
      session_id: sessionBySeatRef.current[seat] ?? undefined,
      config: roomId ? { room_id: roomId } : {},
    };
    sendWithRetry(payload);
  }

  function handleSend() {
    startTurn(draft);
  }

  function handleEnd() {
    if (seat !== "trainee" || !roomId || sendBlocked) return;
    // psych-academy is_end_command: 结束 | 复盘 | stop | debrief
    startTurn("结束");
  }

  function switchSeat(next: WhisperSeat) {
    setSeat(next);
    setDtSessionId(sessionBySeatRef.current[next]);
  }

  function handleNewRoom() {
    retryTimersRef.current.forEach((timer) => clearTimeout(timer));
    retryTimersRef.current.clear();
    sessionBySeatRef.current = { visitor: null, trainee: null };
    setMessages([]);
    setDraft("");
    setBusy(false);
    setCrisisHit(false);
    setRoomClosed(false);
    setRoomId(null);
    setDtSessionId(null);
    setSeat("visitor");
  }

  const canNewRoom = Boolean(roomId || roomClosed || crisisHit);

  // Whisper's seats are served by the out-of-tree psych-academy capability, not
  // by this repository. Where it was never installed every send comes back as
  // `Unknown capability: whisper_visitor` (#963), so say so here rather than
  // letting the learner find out one message in. Still loading (`null`) renders
  // the room as usual, so an install that does have the plugin never waits.
  if (capabilityAvailability(capabilityFilter, "whisper_visitor") === "unavailable") {
    return (
      <div className="flex h-full min-h-0 flex-col items-center justify-center px-6">
        <div className="max-w-md text-center">
          <Ear
            className="mx-auto h-6 w-6 text-[var(--muted-foreground)]"
            aria-hidden
          />
          <h1 className="mt-3 text-sm font-medium text-[var(--foreground)]">
            {t("Whisper is not installed on this server")}
          </h1>
          <p className="mt-1.5 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
            {t(
              "The practice room runs on a separate capability plugin that this deployment does not have. Ask your administrator to install it to use this page.",
            )}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-sm font-medium text-[var(--foreground)]">
            <Ear className="h-4 w-4 text-[var(--primary)]" aria-hidden />
            {t("Whisper")}
          </div>
          <p className="mt-0.5 text-[11px] text-[var(--muted-foreground)]">
            {t("Dual-seat supervision · seat switch (not split-screen)")}
            {dtSessionId ? (
              <span className="ml-2 font-mono opacity-70">
                {t("Session {{id}}", { id: `${dtSessionId.slice(0, 8)}…` })}
              </span>
            ) : null}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {roomId ? <WhisperRoomChip roomId={roomId} /> : null}
          <button
            type="button"
            onClick={handleNewRoom}
            disabled={!canNewRoom}
            className="rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--ring)] hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t("New room")}
          </button>
          <div
            role="tablist"
            aria-label={t("Seat")}
            className="inline-flex rounded-xl border border-[var(--border)] bg-[var(--background)] p-0.5"
          >
            {(["visitor", "trainee"] as const).map((value) => {
              const active = seat === value;
              return (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => switchSeat(value)}
                  className={`rounded-[10px] px-3 py-1.5 text-xs font-medium capitalize transition-colors ${
                    active
                      ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                      : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  }`}
                >
                  {value === "visitor" ? t("visitor") : t("trainee")}
                </button>
              );
            })}
          </div>
          {!connected && (
            <span className="inline-flex items-center gap-1 text-[11px] text-[var(--muted-foreground)]">
              <Loader2 className="h-3 w-3 animate-spin" />
              {everConnected ? t("Reconnecting…") : t("Connecting…")}
            </span>
          )}
        </div>
      </header>

      {(crisisHit || roomClosed) && (
        <div
          role="status"
          className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-amber-800 dark:text-amber-200"
        >
          {crisisHit
            ? t("Crisis redirect detected. Sending is disabled for this room.")
            : t("This whisper room has ended. Sending is disabled.")}{" "}
          {t("You can still copy the room id.")}
        </div>
      )}

      {seat === "trainee" && !roomId && (
        <div
          role="status"
          className="border-b border-[var(--border)] bg-[var(--background)] px-4 py-2 text-xs text-[var(--muted-foreground)]"
        >
          {t("Open the room as Visitor first.")}
        </div>
      )}

      <div
        ref={scrollerRef}
        className="min-h-0 flex-1 overflow-y-auto px-4 py-4"
      >
        <div className="mx-auto w-full max-w-3xl">
          <WhisperMessageList messages={visibleMessages} seat={seat} />
        </div>
      </div>

      <WhisperComposer
        seat={seat}
        draft={draft}
        busy={busy}
        sendDisabled={sendBlocked}
        inputDisabled={inputDisabled}
        showEndButton={seat === "trainee"}
        endDisabled={sendBlocked || !roomId}
        onDraftChange={setDraft}
        onSend={handleSend}
        onEnd={handleEnd}
      />
    </div>
  );
}
