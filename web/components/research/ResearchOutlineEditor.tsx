"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  ChevronDown,
  Plus,
  Play,
  Trash2,
  Loader2,
  CheckCircle2,
  AlertCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { MAX_CONFIRMED_SUBTOPICS, type OutlineItem } from "@/lib/research-types";

/** ``unconfirmed``: nobody can say yet whether the server began this start.
 *  ``unended``: the server did begin it, then lost track of it.
 *  Either may be running and billed, so neither is a failure and nothing in
 *  this editor unlocks them: only a status that settles the run does. */
export type OutlineStatus =
  | "editing"
  | "researching"
  | "unconfirmed"
  | "unended"
  | "done"
  | "failed";

interface ResearchOutlineEditorProps {
  outline: OutlineItem[];
  topic: string;
  onConfirm: (outline: OutlineItem[]) => void;
  status?: OutlineStatus;
  /** Asks the server again about a run in doubt. Read only. */
  onRecheck?: () => void | Promise<void>;
  /** Has the server void an ``unconfirmed`` start that it has not begun.
   *  Given only when the server can. Never starts or stops research. */
  onWithdraw?: () => void | Promise<void>;
}

const DOUBT_BUTTON =
  "rounded-md border border-[var(--border)] px-2 py-1 font-medium transition-colors hover:bg-[var(--muted)] aria-disabled:cursor-not-allowed aria-disabled:opacity-50";

export default function ResearchOutlineEditor({
  outline: initialOutline,
  topic,
  onConfirm,
  status: externalStatus,
  onRecheck,
  onWithdraw,
}: ResearchOutlineEditorProps) {
  const { t } = useTranslation();
  const limitId = useId();
  const doubtId = useId();
  const [items, setItems] = useState<OutlineItem[]>(initialOutline);
  const [localConfirmed, setLocalConfirmed] = useState(false);
  const [sentItems, setSentItems] = useState<OutlineItem[] | null>(null);
  // A start in doubt stays so until the server settles it. ``editing`` settles
  // nothing: it only means no reply is known, which is also what a reload
  // shows too early. ``unended`` is stronger, and does not fall back.
  const [doubt, setDoubt] = useState<"unconfirmed" | "unended" | null>(null);
  const [seenStatus, setSeenStatus] = useState<OutlineStatus>();
  if (externalStatus !== seenStatus) {
    setSeenStatus(externalStatus);
    if (externalStatus === "unended") setDoubt("unended");
    else if (externalStatus === "unconfirmed")
      setDoubt((current) => (current === "unended" ? current : "unconfirmed"));
    else if (externalStatus && externalStatus !== "editing") setDoubt(null);
  }
  const unended = doubt === "unended" || externalStatus === "unended";
  const unconfirmed =
    !unended && (doubt === "unconfirmed" || externalStatus === "unconfirmed");
  const inDoubt = unended || unconfirmed;
  // Auto-collapse once the research is underway / done, but let the user
  // re-expand by clicking the summary header. While editing, stays open.
  // ``userToggled`` latches on the first user click so subsequent
  // status-change re-renders don't keep slamming the card closed.
  const [collapsed, setCollapsed] = useState(false);
  const [userToggled, setUserToggled] = useState(false);

  const locked =
    inDoubt ||
    (externalStatus !== "failed" &&
      (externalStatus === "researching" ||
        externalStatus === "done" ||
        localConfirmed));

  const displayCollapsed = locked && (userToggled ? collapsed : true);

  const toggleCollapsed = useCallback(() => {
    const wasAutoCollapsed = locked && !userToggled;
    setUserToggled(true);
    setCollapsed((c) => (wasAutoCollapsed ? false : !c));
  }, [locked, userToggled]);

  const updateItem = useCallback(
    (index: number, field: keyof OutlineItem, value: string) => {
      setItems((prev) =>
        prev.map((item, i) =>
          i === index ? { ...item, [field]: value } : item,
        ),
      );
    },
    [],
  );

  const removeItem = useCallback((index: number) => {
    setItems((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const addItem = useCallback(() => {
    setItems((prev) =>
      prev.length >= MAX_CONFIRMED_SUBTOPICS
        ? prev
        : [...prev, { title: "", overview: "" }],
    );
  }, []);

  const [asking, setAsking] = useState<"recheck" | "withdraw" | null>(null);
  const [askFailed, setAskFailed] = useState(false);

  const handleConfirm = useCallback(() => {
    const valid = items.filter((item) => item.title.trim());
    if (valid.length === 0 || valid.length > MAX_CONFIRMED_SUBTOPICS) return;
    setLocalConfirmed(true);
    setSentItems(valid);
    setDoubt(null);
    setAskFailed(false);
    onConfirm(valid);
  }, [items, onConfirm]);

  const cardRef = useRef<HTMLDivElement>(null);
  const askedRef = useRef(false);
  // An answer alone unlocks nothing; the status it leads to may.
  const ask = async (question: "recheck" | "withdraw") => {
    const send = question === "recheck" ? onRecheck : onWithdraw;
    if (!send || asking) return;
    askedRef.current = true;
    setAsking(question);
    setAskFailed(false);
    try {
      await send();
    } catch {
      setAskFailed(true);
    } finally {
      setAsking(null);
    }
  };
  // The button that was pressed is gone once the run is settled.
  useEffect(() => {
    if (inDoubt || !askedRef.current) return;
    askedRef.current = false;
    if (document.activeElement === document.body) cardRef.current?.focus();
  }, [inDoubt]);
  const canWithdraw = unconfirmed && Boolean(onWithdraw);

  // Once confirmed here, show what was sent rather than the first proposal.
  const validItems = locked
    ? (sentItems ?? initialOutline).filter((i) => i.title.trim())
    : items;
  // Rows without a title are not sent.
  const planned = items.filter((i) => i.title.trim()).length;
  const extra = planned - MAX_CONFIRMED_SUBTOPICS;
  const full = items.length >= MAX_CONFIRMED_SUBTOPICS;

  const statusLabel = (() => {
    if (unended) return t("End not confirmed");
    if (unconfirmed) return t("Not confirmed");
    if (externalStatus === "done") return t("Research Complete");
    if (externalStatus === "failed")
      return t("Research failed. You can retry.");
    if (externalStatus === "researching" || localConfirmed)
      return t("Researching");
    return null;
  })();

  const StatusIcon =
    inDoubt || externalStatus === "failed"
      ? AlertCircle
      : externalStatus === "done"
        ? CheckCircle2
        : Loader2;

  const headerClickable = locked;

  return (
    <div
      ref={cardRef}
      tabIndex={-1}
      className="my-2 rounded-lg border border-[var(--border)]/30 bg-[var(--background)] shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
    >
      <button
        type="button"
        disabled={!headerClickable}
        onClick={headerClickable ? toggleCollapsed : undefined}
        className={`block w-full text-left ${displayCollapsed ? "" : "border-b border-[var(--border)]/20"} px-4 py-2 ${
          headerClickable
            ? "cursor-pointer transition-colors hover:bg-[var(--muted-foreground)]/[0.025]"
            : "cursor-default"
        }`}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5">
            {headerClickable && (
              <ChevronDown
                size={12}
                className={`shrink-0 text-[var(--muted-foreground)]/50 transition-transform ${
                  displayCollapsed ? "-rotate-90" : ""
                }`}
              />
            )}
            <h3 className="text-[13px] font-semibold text-[var(--foreground)]">
              {t("Research Outline")}
            </h3>
            {displayCollapsed && validItems.length > 0 && (
              <span className="text-[11px] text-[var(--muted-foreground)]/45">
                · {validItems.length} {t("sub-topics")}
              </span>
            )}
          </div>
          {statusLabel && (
            <span className="flex items-center gap-1.5 text-[11px] text-[var(--muted-foreground)]/60">
              <StatusIcon
                size={12}
                className={
                  !inDoubt &&
                  (externalStatus === "researching" ||
                    (!externalStatus && localConfirmed))
                    ? "animate-spin"
                    : ""
                }
              />
              {statusLabel}
            </span>
          )}
        </div>
        {!locked && !collapsed && (
          <p className="mt-0.5 text-[11px] text-[var(--muted-foreground)]/60">
            {t(
              "Review and edit the sub-topics below, then start the research. You can also type in the chat to regenerate the outline.",
            )}
          </p>
        )}
      </button>
      {inDoubt && (
        <div className="space-y-1.5 px-4 py-2 text-[11px] leading-4 text-[var(--foreground)]">
          <div id={doubtId} className="space-y-1.5">
            <p role="status">
              {unended
                ? t(
                    "The server lost track of this research. It may still be running and being billed, so it cannot be started again. Check again later.",
                  )
                : t(
                    "It is not known whether this research has started. It may still be running and being billed, so this outline stays locked.",
                  )}
            </p>
            {canWithdraw && (
              <p>
                {t(
                  "Withdrawing keeps research that has not started from starting, and then unlocks the outline. It does not stop research that has already started.",
                )}
              </p>
            )}
          </div>
          {askFailed && (
            <p role="alert" className="text-[var(--destructive)]">
              {t(
                "Couldn't reach the server. Please check your connection and retry.",
              )}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {onRecheck && (
              <button
                type="button"
                onClick={() => void ask("recheck")}
                // Not ``disabled``: the pressed button must keep focus.
                aria-disabled={asking !== null || undefined}
                aria-describedby={doubtId}
                className={DOUBT_BUTTON}
              >
                {t(asking === "recheck" ? "Checking…" : "Check again")}
              </button>
            )}
            {canWithdraw && (
              <button
                type="button"
                onClick={() => void ask("withdraw")}
                aria-disabled={asking !== null || undefined}
                aria-describedby={doubtId}
                className={DOUBT_BUTTON}
              >
                {t(
                  asking === "withdraw"
                    ? "Checking…"
                    : "Withdraw if not started",
                )}
              </button>
            )}
          </div>
        </div>
      )}
      {!displayCollapsed && (
        <>
          <div className="space-y-0 divide-y divide-[var(--border)]/15">
            {validItems.map((item, index) => (
              <div
                key={index}
                className="group flex items-start gap-2 px-3 py-1.5 transition-colors hover:bg-[var(--muted-foreground)]/[0.02]"
              >
                <span className="mt-[3px] w-4 shrink-0 text-center text-[11px] font-medium tabular-nums leading-tight text-[var(--muted-foreground)]/30">
                  {index + 1}
                </span>
                <div className="min-w-0 flex-1 space-y-0.5">
                  {locked ? (
                    <>
                      <div className="text-[12px] font-medium leading-snug text-[var(--foreground)]">
                        {item.title}
                      </div>
                      {item.overview && (
                        <div className="text-[11px] leading-snug text-[var(--muted-foreground)]/70">
                          {item.overview}
                        </div>
                      )}
                    </>
                  ) : (
                    <>
                      <input
                        type="text"
                        value={item.title ?? ""}
                        onChange={(e) =>
                          updateItem(index, "title", e.target.value)
                        }
                        placeholder={t("Sub-topic title...")}
                        className="w-full bg-transparent text-[12px] font-medium leading-snug text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]/30"
                      />
                      <textarea
                        value={item.overview ?? ""}
                        onChange={(e) =>
                          updateItem(index, "overview", e.target.value)
                        }
                        placeholder={t("Research direction and focus...")}
                        rows={1}
                        className="w-full resize-none bg-transparent text-[11px] leading-snug text-[var(--muted-foreground)]/70 outline-none placeholder:text-[var(--muted-foreground)]/25"
                        style={
                          { fieldSizing: "content" } as React.CSSProperties
                        }
                      />
                    </>
                  )}
                </div>
                {!locked && items.length > 1 && (
                  <button
                    type="button"
                    onClick={() => removeItem(index)}
                    aria-label={t("Remove {{name}}", {
                      name: item.title.trim() || String(index + 1),
                    })}
                    className="mt-0.5 shrink-0 rounded p-0.5 text-[var(--muted-foreground)] opacity-0 transition-all hover:bg-red-500/10 hover:text-[var(--destructive)] focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-[var(--ring)] group-hover:opacity-100"
                  >
                    <Trash2 size={12} />
                  </button>
                )}
              </div>
            ))}
          </div>

          {!locked && (
            <div className="space-y-0.5 border-t border-[var(--border)]/20 px-4 pt-2 text-[11px] leading-4 text-[var(--muted-foreground)]">
              <p
                role="status"
                className="font-medium tabular-nums text-[var(--foreground)]"
              >
                {t("Sub-topics to research: {{planned}} (limit {{limit}})", {
                  planned,
                  limit: MAX_CONFIRMED_SUBTOPICS,
                })}
              </p>
              <p>
                {t(
                  "Each extra sub-topic makes more model and tool calls, which can cost more. Research may also add sub-topics if it finds new leads, up to {{limit}} in total.",
                  { limit: MAX_CONFIRMED_SUBTOPICS },
                )}
              </p>
              {extra > 0 ? (
                <p
                  id={limitId}
                  role="alert"
                  className="text-[var(--destructive)]"
                >
                  {t(
                    "One run can research at most {{limit}} sub-topics. Remove {{extra}} to start.",
                    { limit: MAX_CONFIRMED_SUBTOPICS, extra },
                  )}
                </p>
              ) : full ? (
                <p id={limitId}>
                  {t("Sub-topic limit reached. Remove one to add another.")}
                </p>
              ) : null}
            </div>
          )}

          {!locked && (
            <div className="flex items-center justify-between px-4 py-2">
              <button
                type="button"
                onClick={addItem}
                // Not ``disabled``: adding the last row must not drop focus.
                aria-disabled={full || undefined}
                aria-describedby={full ? limitId : undefined}
                className="flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted-foreground)]/5 hover:text-[var(--foreground)] aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              >
                <Plus size={12} />
                {t("Add sub-topic")}
              </button>
              <button
                type="button"
                onClick={handleConfirm}
                disabled={planned === 0 || extra > 0}
                aria-describedby={extra > 0 ? limitId : undefined}
                className="flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[11px] font-medium text-[var(--primary-foreground)] transition-all hover:opacity-90 disabled:opacity-40"
              >
                <Play size={11} />
                {t(
                  externalStatus === "failed"
                    ? "Retry Research"
                    : "Start Research",
                )}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
