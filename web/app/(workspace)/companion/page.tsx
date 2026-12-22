"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, MessagesSquare, Settings } from "lucide-react";
import { useActiveWorkspaceId } from "@/hooks/useActiveWorkspaceId";
import { randomUuid } from "@/lib/random-uuid";
import { useTranslation } from "react-i18next";
import {
  confirmPersona,
  DEFAULT_HISTORY_LIMIT,
  HISTORY_LIMIT_MAX,
  initCompanion,
  getCompanionHistory,
  streamCompanionMessage,
} from "@/lib/companion-api";
import type { CompanionHistoryMessage, CompanionPersona } from "@/lib/companion-api";
import { CompanionComposer } from "@/components/companion/CompanionComposer";
import { CompanionEmptyState } from "@/components/companion/CompanionEmptyState";
import { CompanionMessageList } from "@/components/companion/CompanionMessageList";
import { CompanionSettings } from "@/components/companion/CompanionSettings";
import { PersonaPicker } from "@/components/companion/PersonaPicker";
import type { CompanionChatMessage } from "@/components/companion/types";

type Stage = "loading" | "personas" | "ready" | "error";

function errorMessage(err: unknown): string {
  return err instanceof Error && err.message ? err.message : String(err);
}

function historyRowsToChatRows(rows: CompanionHistoryMessage[]) {
  const chatRows: CompanionChatMessage[] = [];
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    if (row.role === "user" || row.role === "assistant") {
      chatRows.push({
        id: row.id ?? `companion-hist-${row.role}-${index}`,
        role: row.role,
        content: row.content,
      });
    }
  }
  return chatRows;
}

export default function CompanionPage() {
  const { t } = useTranslation();
  const workspaceId = useActiveWorkspaceId();

  const [stage, setStage] = useState<Stage>("loading");
  const [errorText, setErrorText] = useState<string | null>(null);

  const [partnerId, setPartnerId] = useState<string | null>(null);
  const [personas, setPersonas] = useState<CompanionPersona[] | null>(null);
  const [currentPersonaId, setCurrentPersonaId] = useState<string | null>(null);

  const [messages, setMessages] = useState<CompanionChatMessage[]>([]);
  const [historyStatus, setHistoryStatus] = useState<"loading" | "ready" | "error">("loading");
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [pendingBefore, setPendingBefore] = useState<number | null>(null);
  const [fetchingEarlier, setFetchingEarlier] = useState(false);

  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [typing, setTyping] = useState(false);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const busyRef = useRef(false);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  /** Per sent-row record count captured right before /chat; retry only looks
   * at records appended after this baseline. */
  const sendBaselineRef = useRef<Map<string, number>>(new Map());

  async function init() {
    setStage("loading");
    setErrorText(null);
    setPersonas(null);
    try {
      const result = await initCompanion(workspaceId || undefined);
      setPartnerId(result.partner_id);
      setPersonas(result.personas);
      setCurrentPersonaId(result.persona_id);
      setStage(result.confirmed ? "ready" : "personas");
    } catch (err) {
      setStage("error");
      setErrorText(errorMessage(err));
    }
  }

  useEffect(() => {
    init();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadHistory = useCallback(
    async (before: number | null) => {
      if (before === null) {
        setHistoryStatus("loading");
        setHistoryError(null);
      }
      try {
        const page = await getCompanionHistory(
          before === null ? undefined : { before, limit: DEFAULT_HISTORY_LIMIT },
        );
        const rows = historyRowsToChatRows(page.messages);
        if (before === null) {
          setMessages(rows);
          setHistoryStatus("ready");
        } else {
          setMessages((prev) => [...rows, ...prev]);
        }
        setHasMore(page.next_before !== null);
        setPendingBefore(page.next_before);
      } catch (err) {
        if (before === null) {
          // Surface the failure with a retry instead of pretending the
          // conversation is empty.
          setHistoryStatus("error");
          setHistoryError(errorMessage(err) || t("Something went wrong. Try again."));
        }
        // An earlier-page failure keeps the existing cursor so the user can retry.
      }
    },
    [t],
  );

  useEffect(() => {
    if (stage === "ready") {
      void loadHistory(null);
    }
  }, [stage, loadHistory]);

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (scroller) {
      scroller.scrollTop = scroller.scrollHeight;
    }
  }, [messages, typing]);

  function markFailed(rowId: string, error: string) {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === rowId && m.role === "user" ? { ...m, failed: true, error } : m,
      ),
    );
  }

  async function streamTurn(content: string, rowId: string) {
    try {
      for await (const event of streamCompanionMessage(content)) {
        switch (event.kind) {
          case "thinking":
            setTyping(true);
            break;
          case "content":
            setTyping(false);
            setMessages((prev) => [
              ...prev.map((m) =>
                m.id === rowId && m.failed ? { ...m, failed: undefined, error: undefined } : m,
              ),
              { id: randomUuid(), role: "assistant", content: event.payload.content },
            ]);
            break;
          case "done":
            setTyping(false);
            break;
          case "error":
            setTyping(false);
            markFailed(rowId, event.payload.detail);
            return;
        }
      }
      setTyping(false);
    } catch {
      setTyping(false);
      markFailed(rowId, t("Something went wrong. Try again."));
    }
  }

  async function startTurn(content: string, rowId: string) {
    try {
      // Snapshot the server-side record count right before /chat, so a later
      // retry only inspects records appended by THIS send. Matching the whole
      // history would confuse an earlier identical message with this one.
      const snapshot = await getCompanionHistory({ limit: 1 });
      sendBaselineRef.current.set(rowId, snapshot.total);
      await streamTurn(content, rowId);
    } catch {
      // The snapshot failed before /chat was reached (or the stream threw
      // unexpectedly). Mark the row failed; retry starts over with a fresh
      // snapshot unless a baseline was already recorded.
      setTyping(false);
      markFailed(rowId, t("Something went wrong. Try again."));
    } finally {
      setBusy(false);
      busyRef.current = false;
    }
  }

  function send() {
    const text = draft.trim();
    if (!text || busyRef.current || !partnerId || historyStatus !== "ready") return;
    const row: CompanionChatMessage = { id: randomUuid(), role: "user", content: text };
    setMessages((prev) => [...prev, row]);
    setDraft("");
    setTyping(false);
    setBusy(true);
    busyRef.current = true;
    void startTurn(text, row.id);
  }

  async function retry(message: CompanionChatMessage) {
    if (busyRef.current || message.role !== "user" || !message.failed || !partnerId) return;
    setTyping(false);
    setBusy(true);
    busyRef.current = true;
    try {
      const baseline = sendBaselineRef.current.get(message.id);
      if (baseline === undefined) {
        // Never reached /chat (e.g. its pre-send snapshot failed): no
        // reconciliation is needed — start over with a fresh snapshot.
        await startTurn(message.content, message.id);
        return;
      }
      // Reconcile before resending: /chat has no idempotency key. Only records
      // appended since this send's baseline can belong to this message; an
      // earlier message with the same text must not count as landed.
      const page = await getCompanionHistory({ limit: HISTORY_LIMIT_MAX });
      const fromIndex = Math.max(0, baseline - page.start);
      const addedSinceSend = page.messages.slice(fromIndex);
      const landed = addedSinceSend.some(
        (row) => row.role === "user" && row.content === message.content,
      );
      if (landed) {
        // The server already holds this message (and maybe its reply): the
        // fresh tail is authoritative, so replace the local view rather than
        // merging, which would duplicate rows. Never resend in this branch.
        sendBaselineRef.current.delete(message.id);
        setMessages(historyRowsToChatRows(page.messages));
        setHasMore(page.next_before !== null);
        setPendingBefore(page.next_before);
      } else {
        // Not in the post-send window: resend against the existing failed
        // row. Keep the original baseline so a second failure is reconciled
        // against the same send window.
        await streamTurn(message.content, message.id);
      }
    } catch {
      markFailed(message.id, t("Couldn't reconcile this message. You can try again."));
    } finally {
      setBusy(false);
      busyRef.current = false;
    }
  }

  async function confirmPersonaSelection(personaId: string) {
    if (!partnerId || !personaId) return;
    try {
      const result = await confirmPersona(partnerId, personaId);
      setCurrentPersonaId(result.persona_id);
      setErrorText(null);
      setStage("ready");
    } catch (err) {
      setErrorText(errorMessage(err));
    }
  }

  async function switchPersona(personaId: string) {
    if (!partnerId || personaId === currentPersonaId) return;
    setSwitchingId(personaId);
    setSwitchError(null);
    try {
      await confirmPersona(partnerId, personaId);
      setCurrentPersonaId(personaId);
      setSettingsOpen(false);
    } catch (err) {
      setSwitchError(errorMessage(err));
    } finally {
      setSwitchingId(null);
    }
  }

  async function loadEarlierMessages() {
    if (!partnerId || !hasMore || pendingBefore === null || busyRef.current) return;
    setFetchingEarlier(true);
    try {
      await loadHistory(pendingBefore);
    } catch {
      // Keep the previous cursor visible.
    } finally {
      setFetchingEarlier(false);
    }
  }

  const currentPersona = personas?.find((p) => p.id === currentPersonaId) ?? null;
  const hasAnyPersona = Boolean(personas?.length);

  return (
    <div className="flex h-[calc(100vh-4.25rem)] flex-col bg-[var(--background)]">
      <header className="flex h-[64px] shrink-0 items-center justify-between border-b border-[var(--border)] bg-[var(--card)]/60 px-4 backdrop-blur-sm">
        <div className="flex items-center gap-2.5">
          <MessagesSquare className="h-5 w-5 text-[var(--primary)]" aria-hidden="true" />
          <h1 className="text-sm font-semibold text-[var(--foreground)]">{t("Companion")}</h1>
          {currentPersona && (
            <span className="rounded-full border border-[var(--border)] bg-[var(--background)]/60 px-2.5 py-0.5 text-[11px] text-[var(--muted-foreground)]">
              {currentPersona.name}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {/* Reserved slot for C: unread badges / IM binding. Intentionally empty. */}
          <div data-companion-slot="unread-im" aria-hidden="true" />
          <div className="relative">
            <button
              type="button"
              onClick={() => setSettingsOpen((v) => !v)}
              disabled={!hasAnyPersona}
              aria-label={t("Companion settings")}
              className="grid h-9 w-9 place-items-center rounded-full border border-[var(--border)] text-[var(--muted-foreground)] transition-colors hover:border-[var(--ring)] hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Settings className="h-4 w-4" />
            </button>

            {hasAnyPersona && settingsOpen && (
              <div className="absolute right-0 top-[72px] z-40 w-72 max-w-[calc(100vw-2rem)]">
                {switchError && (
                  <div className="mb-2 flex items-start gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)]/60 px-3 py-2 text-[11px] text-[var(--destructive)]">
                    {switchError}
                  </div>
                )}
                <CompanionSettings
                  personas={personas!}
                  currentId={currentPersonaId}
                  switchingId={switchingId}
                  onSwitch={switchPersona}
                />
                <button
                  type="button"
                  onClick={() => setSettingsOpen(false)}
                  className="mt-2 float-right rounded-lg border border-[var(--border)] bg-transparent px-3 py-1.5 text-xs text-[var(--muted-foreground)] hover:border-[var(--ring)] hover:text-[var(--foreground)]"
                >
                  {t("Cancel")}
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 overflow-hidden">
        {stage === "loading" && (
          <div className="flex h-full flex-col items-center justify-center gap-3">
            <Loader2 className="h-8 w-8 animate-spin text-[var(--muted-foreground)]" />
            <p className="text-sm text-[var(--muted-foreground)]">{t("Initializing your companion…")}</p>
          </div>
        )}

        {stage === "error" && (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-4 text-center">
            <p className="max-w-md text-sm text-[var(--foreground)]">{errorText}</p>
            <button
              type="button"
              onClick={init}
              className="rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90"
            >
              {t("Try again")}
            </button>
          </div>
        )}

        {stage === "personas" && personas && (
          <div className="h-full px-4 py-6">
            {errorText && (
              <div className="mb-4 rounded-xl border border-[var(--border)] bg-[var(--card)]/50 p-3 text-sm text-[var(--destructive)]">
                {errorText}
              </div>
            )}
            <PersonaPicker personas={personas} onConfirm={confirmPersonaSelection} onConfirmDisabled={!partnerId} />
          </div>
        )}

        {stage === "ready" && (
          <div className="flex h-full flex-col">
            <div ref={scrollerRef} className="flex-1 overflow-y-auto px-4 py-4">
              {errorText && (
                <div className="mb-4 rounded-xl border border-[var(--border)] bg-[var(--card)]/50 p-3 text-sm text-[var(--destructive)]">
                  {errorText}
                </div>
              )}
              {historyStatus === "ready" &&
                (messages.length === 0 ? (
                  <CompanionEmptyState />
                ) : (
                  <CompanionMessageList
                    messages={messages}
                    typing={typing}
                    canLoadEarlier={hasMore}
                    isFetchingEarlier={fetchingEarlier}
                    onSendBusy={busy || fetchingEarlier}
                    onLoadEarlier={loadEarlierMessages}
                    onRetry={retry}
                  />
                ))}
              {historyStatus === "loading" && (
                <div className="flex min-h-[200px] flex-col items-center justify-center gap-3">
                  <Loader2 className="h-6 w-6 animate-spin text-[var(--muted-foreground)]" />
                </div>
              )}
              {historyStatus === "error" && (
                <div className="flex min-h-[200px] flex-col items-center justify-center gap-3 px-4 text-center">
                  <p className="text-sm font-medium text-[var(--foreground)]">
                    {t("Something went wrong. Try again.")}
                  </p>
                  {historyError && (
                    <p className="max-w-md text-xs leading-relaxed text-[var(--muted-foreground)]">
                      {historyError}
                    </p>
                  )}
                  <button
                    type="button"
                    onClick={() => loadHistory(null)}
                    className="rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90"
                  >
                    {t("Try again")}
                  </button>
                </div>
              )}
            </div>

            <CompanionComposer
              draft={draft}
              busy={busy}
              inputDisabled={busy || historyStatus !== "ready"}
              onDraftChange={setDraft}
              onSend={send}
            />
          </div>
        )}
      </main>
    </div>
  );
}
