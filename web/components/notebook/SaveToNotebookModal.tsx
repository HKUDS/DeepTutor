"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Loader2,
  MessageSquare,
  NotebookPen,
  Plus,
  Sparkles,
  User,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import PickerShell from "@/components/common/PickerShell";
import PickerHeader from "@/components/common/PickerHeader";
import { apiFetch, apiUrl } from "@/lib/api";
import {
  createNotebook,
  listNotebooks,
  type NotebookSummary as RealNotebookSummary,
} from "@/lib/notebook-api";
import {
  canSaveMessage,
  isSavedByDefault,
  type NotebookMessageStatus,
} from "@/lib/conversation-notebook-save";
import { describeBookRequestFailure } from "@/lib/book-failure";
import { notify } from "@/lib/notifications";

const AddToNote = dynamic(
  () => import("@/features/notes/components/AddToNote"),
  { ssr: false },
);

type RecordType =
  "solve" | "question" | "research" | "chat" | "co_writer" | "tutorbot";

export interface NotebookSavePayload {
  recordType: RecordType;
  title: string;
  userQuery: string;
  output: string;
  metadata?: Record<string, unknown>;
  kbName?: string | null;
}

export interface NotebookSaveMessage {
  role: "user" | "assistant" | "system";
  content: string;
  capability?: string;
  /** Absent for a settled message. */
  status?: NotebookMessageStatus;
}

const STATUS_LABEL_KEYS: Record<NotebookMessageStatus, string> = {
  unsent: "Not sent",
  unconfirmed: "Not confirmed",
  pending: "Generating…",
  incomplete: "This reply did not finish.",
};

interface SaveToNotebookModalProps {
  open: boolean;
  payload: NotebookSavePayload | null;
  /**
   * Optional list of chat messages. When provided, the modal switches to
   * "selection mode" and lets the user pick which messages to include in the
   * saved notebook record. The transcript / userQuery in the final request
   * are rebuilt from the selected subset, while other fields (recordType,
   * metadata, kbName) come from `payload`.
   *
   * Both are read once, when the dialog opens. The conversation can go on
   * changing behind it, and must not undo the choices made here.
   */
  messages?: NotebookSaveMessage[] | null;
  onClose: () => void;
  /** Replaces the default success toast with the caller's own feedback. */
  onSaved?: (result: { summary: string }) => void;
}

/** What the learner is told; `detail` is the raw cause, folded away. */
interface SaveFailure {
  title: string;
  body?: string;
  detail?: string;
}

/** Nothing was written for certain, so saving again cannot make a copy. */
class NotSavedError extends Error {
  readonly reason: string;

  constructor(reason: string, detail = "") {
    super(detail);
    this.reason = reason;
  }
}

function parseSseEvents(
  buffer: string,
): Array<{ payload: Record<string, unknown> }> {
  const events: Array<{ payload: Record<string, unknown> }> = [];
  const chunks = buffer.split("\n\n");
  for (let i = 0; i < chunks.length - 1; i += 1) {
    const lines = chunks[i]
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const dataLine = lines.find((line) => line.startsWith("data:"));
    if (!dataLine) continue;
    try {
      const payload = JSON.parse(dataLine.slice(5).trim()) as Record<
        string,
        unknown
      >;
      events.push({ payload });
    } catch {
      continue;
    }
  }
  return events;
}

function roleLabelKey(role: NotebookSaveMessage["role"]): string {
  if (role === "user") return "User";
  if (role === "assistant") return "Assistant";
  return "System";
}

function buildTranscript(
  messages: NotebookSaveMessage[],
  incompleteNote: string,
): string {
  return messages
    .map((msg) => {
      const role =
        msg.role === "user"
          ? "User"
          : msg.role === "assistant"
            ? "Assistant"
            : "System";
      // Said in the body, so the summary and every later reader see it too.
      const note = msg.status === "incomplete" ? `> ${incompleteNote}\n\n` : "";
      return `## ${role}\n${note}${msg.content}`;
    })
    .join("\n\n");
}

function buildUserQuery(messages: NotebookSaveMessage[]): string {
  return messages
    .filter((msg) => msg.role === "user")
    .map((msg) => msg.content)
    .join("\n\n");
}

function deriveTitle(
  messages: NotebookSaveMessage[],
  fallback: string,
): string {
  const firstUser = messages.find((msg) => msg.role === "user");
  const candidate = firstUser?.content.trim();
  if (!candidate) return fallback;
  return candidate.slice(0, 80);
}

function defaultIndexes(messages: NotebookSaveMessage[]): number[] {
  return messages.flatMap((msg, idx) => (isSavedByDefault(msg) ? [idx] : []));
}

/**
 * Compute the indexes of the most recent N "turns". A turn is loosely
 * defined as a user message plus any assistant/system messages that follow
 * it until the next user message. When N exceeds the available turn count
 * we start from the first turn. Messages that need picking by hand are neither
 * counted nor returned.
 */
function indexesForLastTurns(
  messages: NotebookSaveMessage[],
  turnCount: number,
): number[] {
  if (messages.length === 0 || turnCount <= 0) return [];
  const userPositions: number[] = [];
  messages.forEach((msg, idx) => {
    if (msg.role === "user" && isSavedByDefault(msg)) userPositions.push(idx);
  });
  if (userPositions.length === 0) return defaultIndexes(messages);
  const startUserIdx = Math.max(0, userPositions.length - turnCount);
  const startMessageIdx = userPositions[startUserIdx];
  return defaultIndexes(messages).filter((idx) => idx >= startMessageIdx);
}

export default function SaveToNotebookModal({
  open,
  payload: livePayload,
  messages: liveMessages,
  onClose,
  onSaved,
}: SaveToNotebookModalProps) {
  const { t } = useTranslation();
  // Taken during render, so the dialog never paints the previous opening.
  const [captured, setCaptured] = useState(false);
  const [snapshot, setSnapshot] = useState<Pick<
    SaveToNotebookModalProps,
    "payload" | "messages"
  > | null>(null);
  if (open && livePayload && !captured) {
    setCaptured(true);
    setSnapshot({ payload: livePayload, messages: liveMessages });
  } else if (!open && captured) {
    setCaptured(false);
  }
  const payload = snapshot?.payload ?? null;
  const messages = snapshot?.messages;
  const [notebooks, setNotebooks] = useState<RealNotebookSummary[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [titleEdited, setTitleEdited] = useState(false);
  const [summaryPreview, setSummaryPreview] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingNotebooks, setIsLoadingNotebooks] = useState(false);
  const [failure, setFailure] = useState<SaveFailure | null>(null);
  const [selectedMessageIdx, setSelectedMessageIdx] = useState<Set<number>>(
    new Set(),
  );
  // Creating a notebook without leaving the dialog: having to go find the
  // Notebooks page mid-save was the single most-reported friction here.
  const [newNotebookName, setNewNotebookName] = useState("");
  const [isCreatingNotebook, setIsCreatingNotebook] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const hasMessageSelection = Array.isArray(messages) && messages.length > 0;
  const totalMessages = messages?.filter(canSaveMessage).length ?? 0;
  const defaultMessageIdx = messages ? defaultIndexes(messages) : [];

  useEffect(() => {
    if (!open) setIsLoading(false);
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [open]);

  useEffect(() => {
    if (!snapshot) return;
    const { payload, messages } = snapshot;
    setSummaryPreview("");
    setFailure(null);
    setSelectedIds([]);
    setTitleEdited(false);
    setNewNotebookName("");
    if (messages?.length) {
      const initial = defaultIndexes(messages);
      setSelectedMessageIdx(new Set(initial));
      setTitle(
        deriveTitle(
          initial.map((idx) => messages[idx]),
          payload?.title || "",
        ),
      );
    } else {
      setSelectedMessageIdx(new Set());
      setTitle(payload?.title || "");
    }
    setIsLoadingNotebooks(true);
    void (async () => {
      try {
        const list = await listNotebooks();
        // Damaged notebooks cannot accept a record — the backend skips them
        // — so they are not offered as a destination.
        setNotebooks(list.filter((notebook) => !notebook.unreadable));
      } catch {
        setNotebooks([]);
      } finally {
        setIsLoadingNotebooks(false);
      }
    })();
  }, [snapshot]);

  /**
   * Re-read the record counts after a save that did not simply succeed. The
   * server may have written the record before the answer was lost, and the
   * count next to each notebook is how the learner can tell before retrying.
   */
  const refreshNotebooks = async () => {
    try {
      const list = await listNotebooks();
      const writable = list.filter((notebook) => !notebook.unreadable);
      setNotebooks(writable);
      setSelectedIds((prev) =>
        prev.filter((id) => writable.some((notebook) => notebook.id === id)),
      );
    } catch {
      // Keep the list already on screen; the save error is what matters.
    }
  };

  const handleCreateNotebook = async () => {
    const name = newNotebookName.trim();
    if (!name || isCreatingNotebook) return;
    setIsCreatingNotebook(true);
    setFailure(null);
    try {
      const created = await createNotebook({ name });
      setNotebooks((prev) => [created, ...prev]);
      // Pre-select it: the user made this notebook in order to save here.
      setSelectedIds([created.id]);
      setNewNotebookName("");
    } catch (err) {
      setFailure({ title: err instanceof Error ? err.message : String(err) });
    } finally {
      setIsCreatingNotebook(false);
    }
  };

  const orderedSelectedMessages = useMemo<NotebookSaveMessage[]>(() => {
    if (!hasMessageSelection || !messages) return [];
    const indexes = Array.from(selectedMessageIdx).sort((a, b) => a - b);
    return indexes
      .map((idx) => messages[idx])
      .filter((msg): msg is NotebookSaveMessage => Boolean(msg));
  }, [hasMessageSelection, messages, selectedMessageIdx]);

  // When the user hasn't manually edited the title yet, keep it in sync
  // with the first selected user message so it stays meaningful as the
  // selection changes.
  useEffect(() => {
    if (!open || !hasMessageSelection || titleEdited) return;
    const next = deriveTitle(orderedSelectedMessages, payload?.title || "");
    setTitle(next);
  }, [
    open,
    hasMessageSelection,
    titleEdited,
    orderedSelectedMessages,
    payload?.title,
  ]);

  const effectiveOutput = useMemo(() => {
    if (hasMessageSelection) {
      return buildTranscript(
        orderedSelectedMessages,
        t("This reply did not finish."),
      );
    }
    return payload?.output || "";
  }, [hasMessageSelection, orderedSelectedMessages, payload?.output, t]);

  const effectiveUserQuery = useMemo(() => {
    if (hasMessageSelection) {
      return buildUserQuery(orderedSelectedMessages);
    }
    return payload?.userQuery || "";
  }, [hasMessageSelection, orderedSelectedMessages, payload?.userQuery]);

  const canSave = useMemo(
    () =>
      Boolean(
        payload &&
        title.trim() &&
        selectedIds.length > 0 &&
        effectiveOutput.trim() &&
        (!hasMessageSelection || orderedSelectedMessages.length > 0),
      ),
    [
      payload,
      title,
      selectedIds.length,
      effectiveOutput,
      hasMessageSelection,
      orderedSelectedMessages.length,
    ],
  );

  const toggleNotebook = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const toggleMessage = (idx: number) => {
    setSelectedMessageIdx((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) {
        next.delete(idx);
      } else {
        next.add(idx);
      }
      return next;
    });
  };

  const selectAllMessages = () => {
    if (!messages) return;
    setSelectedMessageIdx(new Set(defaultIndexes(messages)));
  };

  const clearMessages = () => {
    setSelectedMessageIdx(new Set());
  };

  const selectLastTurns = (turnCount: number) => {
    if (!messages) return;
    setSelectedMessageIdx(new Set(indexesForLastTurns(messages, turnCount)));
  };

  const handleSave = async () => {
    if (!payload || !canSave) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setIsLoading(true);
    setFailure(null);
    setSummaryPreview("");

    const metadata: Record<string, unknown> = { ...(payload.metadata || {}) };
    if (hasMessageSelection && messages) {
      metadata.message_count = orderedSelectedMessages.length;
      metadata.total_message_count = totalMessages;
      metadata.selected_message_indexes = Array.from(selectedMessageIdx).sort(
        (a, b) => a - b,
      );
    }

    try {
      const response = await apiFetch(
        apiUrl("/api/notebooks/actions/add-record-with-summary"),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            notebook_ids: selectedIds,
            record_type: payload.recordType,
            title: title.trim(),
            user_query: effectiveUserQuery,
            output: effectiveOutput,
            metadata,
            kb_name: payload.kbName || null,
          }),
          signal: controller.signal,
        },
      );

      if (controller.signal.aborted) return;
      if (!response.ok || !response.body) {
        const { status } = response;
        // Refused before the save began. A gateway answering 408 or 5xx says
        // nothing about what the server behind it went on to do.
        if (status >= 400 && status < 500 && status !== 408) {
          throw new NotSavedError(
            t(
              "Something went wrong. If trying again does not help, the details below show why.",
            ),
            `HTTP ${status}`,
          );
        }
        throw new Error(`HTTP ${status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalSummary = "";

      while (true) {
        const { done, value } = await reader.read();
        if (controller.signal.aborted) return;
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lastSeparator = buffer.lastIndexOf("\n\n");
        if (lastSeparator === -1) continue;

        const consumable = buffer.slice(0, lastSeparator + 2);
        buffer = buffer.slice(lastSeparator + 2);

        for (const event of parseSseEvents(consumable)) {
          const type = String(event.payload.type || "");
          if (type === "summary_chunk") {
            const chunk = String(event.payload.content || "");
            finalSummary += chunk;
            setSummaryPreview(finalSummary);
          } else if (type === "error") {
            const detail = String(event.payload.detail || "");
            // Only the server knows whether it had started writing.
            if (event.payload.saved !== false) throw new Error(detail);
            throw new NotSavedError(
              [
                t("The summary could not be generated, so nothing was saved."),
                t(describeBookRequestFailure(detail).message),
              ].join(" "),
              detail,
            );
          } else if (type === "result") {
            // The backend skips notebooks it cannot write to and still
            // returns a record, so success has to be judged by which
            // notebooks actually accepted it — not by the response arriving.
            const accepted = Array.isArray(event.payload.added_to_notebooks)
              ? (event.payload.added_to_notebooks as string[])
              : [];
            const rejected = selectedIds.filter((id) => !accepted.includes(id));
            if (!accepted.length) {
              throw new NotSavedError(
                t(
                  "No notebook accepted this save. Their files may be missing or damaged.",
                ),
              );
            }
            const summary = String(event.payload.summary || finalSummary);
            setSummaryPreview(summary);
            if (rejected.length) {
              // Partial success: say what missed and what did not.
              const namesOf = (ids: string[]) =>
                ids
                  .map((id) => notebooks.find((n) => n.id === id)?.name ?? id)
                  .join("、");
              const title = t("Could not save to: {{names}}", {
                names: namesOf(rejected),
              });
              setFailure({
                title,
                body: `${t("Saved to")}: ${namesOf(accepted)}`,
              });
              // Such a caller may close the dialog, taking this with it.
              if (onSaved) notify(title, { tone: "error", durationMs: 10000 });
              // Saving again must not add a second copy where it worked.
              setSelectedIds(rejected);
              void refreshNotebooks();
            }
            if (onSaved) onSaved({ summary });
            else if (!rejected.length) {
              notify(t("Saved to notebook."), { tone: "success" });
            }
            setIsLoading(false);
            if (!rejected.length) onClose();
            return;
          }
        }
      }

      throw new Error(t("Notebook save stream ended unexpectedly."));
    } catch (err) {
      if (controller.signal.aborted) return;
      const detail = err instanceof Error ? err.message : String(err);
      if (err instanceof NotSavedError) {
        setFailure({
          title: t("Failed to save to notebook."),
          body: err.reason,
          detail,
        });
      } else {
        setFailure({
          title: t("It is not clear whether this was saved"),
          body: t(
            "It may already be in the collection. Check there before saving again, or you could end up with two copies.",
          ),
          detail,
        });
        // Picking a notebook again, next to its fresh count, is what makes a
        // second save deliberate rather than a reflex.
        setSelectedIds([]);
      }
      setIsLoading(false);
      void refreshNotebooks();
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
        setIsLoading(false);
      }
    }
  };

  // payload may be null while the parent is preparing the save context.
  // Treat that as "not open" so the shell never renders without content.
  const isOpen = open && captured;

  const selectedMessageCount = selectedMessageIdx.size;
  // "Select all" leaves out what has to be picked by hand.
  const allMessagesSelected =
    defaultMessageIdx.length > 0 &&
    selectedMessageCount === defaultMessageIdx.length &&
    defaultMessageIdx.every((idx) => selectedMessageIdx.has(idx));

  return (
    <PickerShell
      open={isOpen}
      onClose={onClose}
      labelledBy="save-to-notebook-title"
      zIndex={80}
      className="p-4 backdrop-blur-md"
      backdropClass="bg-[var(--background)]/65"
    >
      <div className="surface-card flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--card)] text-[var(--card-foreground)] shadow-[0_22px_70px_rgba(0,0,0,0.18)]">
        <PickerHeader
          icon={NotebookPen}
          titleId="save-to-notebook-title"
          title={t("Save to Notebook")}
          subtitle={
            hasMessageSelection
              ? t(
                  "Choose which messages to include, pick one or more notebooks, and a summary will be generated automatically.",
                )
              : t(
                  "Select one or more notebooks. A summary will be generated automatically.",
                )
          }
          onClose={onClose}
        />

        <AddToNote
          title={title}
          markdown={effectiveOutput}
          sourceId={String(
            payload?.metadata?.session_id ||
              payload?.metadata?.material_id ||
              "",
          )}
          sourceUrl={String(
            payload?.metadata?.source_url ||
              (payload?.metadata?.session_id
                ? `/chat/${encodeURIComponent(String(payload.metadata.session_id))}`
                : ""),
          )}
        />

        <div className="flex-1 space-y-5 overflow-y-auto bg-[var(--background)]/40 px-5 py-5">
          <div>
            <label className="mb-2 block text-sm font-medium text-[var(--foreground)]">
              {t("Title")}
            </label>
            <input
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
                setTitleEdited(true);
              }}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--card)] px-4 py-2.5 text-sm text-[var(--foreground)] outline-none transition focus:border-[var(--primary)]/60 focus:ring-2 focus:ring-[var(--primary)]/15"
            />
          </div>

          {hasMessageSelection && messages && (
            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <label className="block text-sm font-medium text-[var(--foreground)]">
                  {t("Messages to include")}
                </label>
                <span className="text-xs text-[var(--muted-foreground)]">
                  {t("{{selected}} of {{total}} selected", {
                    selected: selectedMessageCount,
                    total: totalMessages,
                  })}
                </span>
              </div>
              <div className="mb-2 flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={selectAllMessages}
                  disabled={allMessagesSelected || !defaultMessageIdx.length}
                  className="rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {t("Select all")}
                </button>
                <button
                  type="button"
                  onClick={clearMessages}
                  disabled={selectedMessageCount === 0}
                  className="rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {t("Clear")}
                </button>
                <button
                  type="button"
                  onClick={() => selectLastTurns(1)}
                  className="rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)]"
                >
                  {t("Last turn")}
                </button>
                <button
                  type="button"
                  onClick={() => selectLastTurns(3)}
                  className="rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)]"
                >
                  {t("Last 3 turns")}
                </button>
              </div>
              <div className="max-h-72 space-y-1.5 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)] p-2">
                {messages.map((msg, idx) => {
                  const selected = selectedMessageIdx.has(idx);
                  const Icon =
                    msg.role === "user"
                      ? User
                      : msg.role === "assistant"
                        ? Sparkles
                        : MessageSquare;
                  const preview = msg.content.replace(/\s+/g, " ").trim();
                  const empty = preview.length === 0;
                  return (
                    <button
                      key={idx}
                      type="button"
                      aria-pressed={selected}
                      disabled={!canSaveMessage(msg)}
                      onClick={() => toggleMessage(idx)}
                      className={`flex w-full items-start gap-3 rounded-lg border px-3 py-2 text-left transition disabled:cursor-not-allowed disabled:opacity-60 ${
                        selected
                          ? "border-[var(--primary)]/40 bg-[var(--primary)]/8"
                          : "border-transparent hover:border-[var(--border)] hover:bg-[var(--muted)]/40"
                      }`}
                    >
                      <span
                        className={`mt-0.5 flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-md border transition-colors ${
                          selected
                            ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                            : "border-[var(--border)] text-transparent"
                        }`}
                      >
                        <Check className="h-3 w-3" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="mb-0.5 flex items-center gap-1.5 text-[11px] font-medium text-[var(--muted-foreground)]">
                          <Icon className="h-3 w-3" />
                          <span>{t(roleLabelKey(msg.role))}</span>
                          <span className="text-[var(--muted-foreground)]/60">
                            ·
                          </span>
                          <span>#{idx + 1}</span>
                          {msg.status && (
                            <span className="text-[var(--destructive)]">
                              {t(STATUS_LABEL_KEYS[msg.status])}
                            </span>
                          )}
                        </div>
                        <p
                          className={`line-clamp-2 text-xs leading-5 ${
                            empty
                              ? "italic text-[var(--muted-foreground)]/70"
                              : "text-[var(--foreground)]/85"
                          }`}
                        >
                          {empty ? t("(empty message)") : preview}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div>
            <div className="mb-2 flex items-center justify-between">
              <label className="block text-sm font-medium text-[var(--foreground)]">
                {t("Notebooks")}
              </label>
              {selectedIds.length > 0 && (
                <span className="text-xs text-[var(--muted-foreground)]">
                  {selectedIds.length} {t("selected")}
                </span>
              )}
            </div>
            <div className="max-h-64 space-y-2 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)] p-2">
              {isLoadingNotebooks ? (
                <div className="flex items-center justify-center px-3 py-8">
                  <Loader2 className="h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
                </div>
              ) : notebooks.length === 0 ? (
                <div className="flex flex-col items-center gap-2.5 px-3 py-6 text-center text-sm text-[var(--muted-foreground)]">
                  <NotebookPen className="h-5 w-5 text-[var(--muted-foreground)]/60" />
                  <span>{t("No notebooks yet.")}</span>
                </div>
              ) : (
                notebooks.map((notebook) => {
                  const selected = selectedIds.includes(notebook.id);
                  return (
                    <button
                      key={notebook.id}
                      aria-pressed={selected}
                      onClick={() => toggleNotebook(notebook.id)}
                      className={`flex w-full items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition ${
                        selected
                          ? "border-[var(--primary)]/40 bg-[var(--primary)]/8"
                          : "border-transparent hover:border-[var(--border)] hover:bg-[var(--muted)]/40"
                      }`}
                    >
                      <div
                        className="mt-1 h-3 w-3 shrink-0 rounded-full"
                        style={{
                          backgroundColor: notebook.color || "var(--primary)",
                        }}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <div className="text-sm font-medium text-[var(--foreground)]">
                            {notebook.name}
                          </div>
                          <span
                            className={`flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-md border transition-colors ${
                              selected
                                ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                                : "border-[var(--border)] text-transparent"
                            }`}
                            style={{ width: 18, height: 18 }}
                          >
                            <Check className="h-3 w-3" />
                          </span>
                        </div>
                        {notebook.description && (
                          <p className="mt-1 line-clamp-2 text-xs text-[var(--muted-foreground)]">
                            {notebook.description}
                          </p>
                        )}
                        <div className="mt-1 text-[11px] text-[var(--muted-foreground)]/85">
                          {notebook.record_count ?? 0} {t("records")}
                        </div>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
            {!isLoadingNotebooks && (
              <div className="mt-2 flex items-center gap-2">
                <input
                  value={newNotebookName}
                  onChange={(event) => setNewNotebookName(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") void handleCreateNotebook();
                  }}
                  placeholder={t("New notebook")}
                  aria-label={t("New notebook")}
                  className="flex-1 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]/50"
                />
                <button
                  type="button"
                  onClick={() => void handleCreateNotebook()}
                  disabled={!newNotebookName.trim() || isCreatingNotebook}
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1.5 text-[12.5px] font-medium text-[var(--primary-foreground)] disabled:opacity-40"
                >
                  {isCreatingNotebook ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Plus className="h-3.5 w-3.5" />
                  )}
                  {t("Create")}
                </button>
              </div>
            )}
          </div>

          <div>
            <div className="mb-2 text-sm font-medium text-[var(--foreground)]">
              {t("Summary preview")}
            </div>
            <div className="min-h-24 rounded-xl border border-[var(--border)] bg-[var(--card)] px-4 py-3 text-sm leading-6 text-[var(--foreground)]/85">
              {summaryPreview || (
                <span className="text-[var(--muted-foreground)]">
                  {t("The generated summary will appear here during saving.")}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Outside the scroll area: beside the button that caused it. */}
        {failure && (
          <div className="max-h-40 shrink-0 overflow-y-auto border-t border-[var(--destructive)]/30 bg-[var(--destructive)]/8 px-5 py-3 text-sm">
            <div role="alert">
              <p className="font-medium text-[var(--destructive)]">
                {failure.title}
              </p>
              {failure.body && <p className="mt-1 leading-5">{failure.body}</p>}
            </div>
            {failure.detail && (
              <details className="mt-1.5 text-xs text-[var(--muted-foreground)]">
                <summary className="cursor-pointer">
                  {t("Technical details")}
                </summary>
                <p className="mt-1 break-words">{failure.detail}</p>
              </details>
            )}
          </div>
        )}

        <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] bg-[var(--card)] px-5 py-4">
          <button
            onClick={onClose}
            className="rounded-xl px-4 py-2 text-sm text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
          >
            {t("Cancel")}
          </button>
          <button
            onClick={handleSave}
            disabled={!canSave || isLoading}
            className="btn-primary inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
            {isLoading ? t("Saving...") : t("Save")}
          </button>
        </div>
      </div>
    </PickerShell>
  );
}
