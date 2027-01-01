"use client";

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { History } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  createBudgetDraft,
  estimateDraftTokens,
  projectBudget,
  type ContextBudget,
} from "@/features/chat/model/context-budget";
import type { LLMSelection } from "@/features/chat/model/protocol";
import {
  requestContextSummary,
  type ContextBranch,
  type ContextSummary,
} from "@/features/chat/transport/context-summary";
import type { LLMOption } from "@/lib/llm-options";
import { isApiError } from "@/shared/api/errors";
import Tooltip from "@/shared/ui/Tooltip";

export type {
  ContextBudget,
  ContextBudgetSegment,
} from "@/features/chat/model/context-budget";

/**
 * Mid-tone hues only. The swatches and the stacked bar sit on --popover,
 * which flips between near-white and near-black, so anything very light or
 * very dark vanishes in one of the two themes. Red is deliberately absent:
 * a segment being large is information, not an error.
 */
const SEGMENT_COLORS: Record<string, string> = {
  messages: "#6366f1",
  system_prompt: "#0ea5e9",
  system_tools: "#14b8a6",
  mcp_tools: "#10b981",
  tool_manifest: "#84cc16",
  extended_tools: "#f59e0b",
  persona_style: "#f97316",
  partner_turn_policy: "#d946ef",
  memory: "#a855f7",
  learning_journal: "#3b82f6",
  knowledge_base_note: "#8b5cf6",
  skills: "#06b6d4",
  sources: "#0891b2",
  notebooks: "#e879a3",
  workspace: "#65a30d",
  workspace_instructions: "#0d9488",
  capability: "#64748b",
};

const FALLBACK_COLORS = [
  "#6366f1",
  "#0ea5e9",
  "#14b8a6",
  "#f59e0b",
  "#a855f7",
  "#64748b",
];

function segmentColor(key: string): string {
  const known = SEGMENT_COLORS[key];
  if (known) return known;
  // An unrecognized key means the backend grew a segment this build doesn't
  // know about; hash it to a stable colour instead of dropping the row.
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return FALLBACK_COLORS[hash % FALLBACK_COLORS.length];
}

/**
 * Mirrors formatCompactTokens in components/settings/ServiceConfigEditor.tsx,
 * but keeps one decimal and a lowercase "k" so the header reads like a budget
 * ("895.3k / 1M") rather than a spec sheet. Copied rather than shared because
 * that helper is module-private over there.
 */
function formatTokens(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0";
  const compact = (scaled: number) => scaled.toFixed(1).replace(/\.0$/, "");
  if (value >= 1_000_000) return `${compact(value / 1_000_000)}M`;
  if (value >= 1_000) return `${compact(value / 1_000)}k`;
  return String(Math.round(value));
}

function formatPercent(share: number): string {
  if (!Number.isFinite(share) || share <= 0) return "0%";
  if (share < 1) return "<1%";
  if (share < 10) return `${share.toFixed(1).replace(/\.0$/, "")}%`;
  return `${Math.round(share)}%`;
}

/**
 * Tiny ring gauge; inherits the chip's colour so tone changes carry over.
 * Sized 16 to sit level with the lucide icons the neighbouring composer
 * selectors render at `size={16}`.
 */
function UsageRing({ share }: { share: number }) {
  const radius = 6.5;
  const circumference = 2 * Math.PI * radius;
  const filled = Math.min(100, Math.max(0, share)) / 100;
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      aria-hidden="true"
      className="-rotate-90 shrink-0"
    >
      <circle
        cx="8"
        cy="8"
        r={radius}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        className="opacity-25"
      />
      <circle
        cx="8"
        cy="8"
        r={radius}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - filled)}
      />
    </svg>
  );
}

function SegmentRow({
  color,
  label,
  tokens,
  share,
  bordered = false,
}: {
  color: string;
  label: string;
  tokens: number;
  share: number;
  bordered?: boolean;
}) {
  return (
    <div className="flex items-center gap-2">
      <span
        className={`h-2 w-2 shrink-0 rounded-[2px] ${
          bordered ? "border border-[var(--border)]" : ""
        }`}
        style={{ backgroundColor: color }}
      />
      <span className="min-w-0 flex-1 truncate text-[11.5px] text-[var(--foreground)]">
        {label}
      </span>
      <span className="shrink-0 text-[11.5px] tabular-nums text-[var(--muted-foreground)]">
        {formatTokens(tokens)}
      </span>
      <span className="w-9 shrink-0 text-right text-[11px] tabular-nums text-[var(--muted-foreground)]/70">
        {formatPercent(share)}
      </span>
    </div>
  );
}

/** This is the last sent input until a draft or model change requires a
 * projection. The original request stays available in the disclosure below. */
const emptyDraft = createBudgetDraft();

export default function ContextBudgetChip({
  budget,
  model = null,
  draft = emptyDraft,
  attachmentTokens = 0,
  branch,
  selection = null,
  busy = false,
}: {
  budget: ContextBudget | null;
  model?: LLMOption | null;
  draft?: ReturnType<typeof createBudgetDraft>;
  attachmentTokens?: number;
  branch?: ContextBranch;
  selection?: LLMSelection | null;
  busy?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const [summary, setSummary] = useState<ContextSummary>();
  const [loading, setLoading] = useState<"view" | "compact" | null>(null);
  const [error, setError] = useState("");
  const [unchanged, setUnchanged] = useState(false);
  const [historyDelta, setHistoryDelta] = useState(0);
  const text = useSyncExternalStore(
    draft.subscribe,
    draft.snapshot,
    emptyDraft.snapshot,
  );
  const draftTokens =
    useMemo(() => estimateDraftTokens(text), [text]) + attachmentTokens;
  const plan = projectBudget(budget, model, draftTokens, historyDelta);

  // The composer keys this component by workspace, session and visible leaf.
  // A response for an old branch must never show up in a new one.
  useEffect(() => () => request.current?.abort(), []);

  async function run(action: "view" | "compact") {
    if (!branch || request.current || (action === "compact" && busy)) return;
    const controller = new AbortController();
    request.current = controller;
    setError("");
    setLoading(action);
    setUnchanged(false);
    try {
      const result = await requestContextSummary(
        branch,
        action,
        selection,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setSummary(result);
      setUnchanged(action === "compact" && !result.compacted);
      if (
        result.compacted &&
        Number.isFinite(result.history_tokens) &&
        Number.isFinite(result.previous_history_tokens)
      ) {
        setHistoryDelta(
          (delta) =>
            delta + result.history_tokens - result.previous_history_tokens,
        );
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(
        isApiError(err) && err.status === 409
          ? t("contextBudget.busy")
          : t("contextBudget.failed"),
      );
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setLoading(null);
    }
  }

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (rootRef.current && !rootRef.current.contains(target)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  // Older transcripts may have a persisted branch but no usage event.
  // Keep summary actions reachable without inventing a zero-percent reading.
  const hasGauge = plan.window > 0 && (!!budget || draftTokens > 0);
  if (!hasGauge && !branch) return null;
  const usedShare = hasGauge ? (plan.input / plan.window) * 100 : 0;
  const usedPercentLabel = formatPercent(usedShare);
  const segments = (budget?.segments ?? []).filter(
    (segment) =>
      segment &&
      typeof segment.key === "string" &&
      segment.key.length > 0 &&
      Number.isFinite(segment.tokens) &&
      segment.tokens > 0,
  );
  const sources = {
    global: t("contextBudget.shared"),
    manual: t("Manual"),
    metadata: t("Provider metadata"),
    known_model: t("Model catalog (models.dev)"),
    default: t("Conservative fallback (not detected)"),
  };
  const rows =
    !budget && !model?.output_target
      ? []
      : [
          {
            label: t("contextBudget.input"),
            tokens: plan.input,
            color: "#6366f1",
          },
          {
            label: t("contextBudget.reservedOutput"),
            tokens: plan.reserved,
            color: "#14b8a6",
          },
          {
            label: t("contextBudget.safetyMargin"),
            tokens: plan.margin,
            color: "#d97706",
          },
          {
            label: t("contextBudget.freeSpace"),
            tokens: plan.available,
            color: "var(--muted)",
          },
        ];
  const nearFull =
    hasGauge && (plan.constrained || plan.available === 0 || usedShare >= 90);
  const estimated = plan.projected || !budget?.calibrated;
  const modelLabel = plan.model || "";
  const usageLabel = t("contextBudget.chipAria", { percent: usedPercentLabel });
  const label = !hasGauge
    ? t("contextBudget.viewSummary")
    : budget
      ? usageLabel
      : usageLabel + " · " + t("contextBudget.draftOnly");
  return (
    <div ref={rootRef} className="relative">
      <Tooltip
        label={label}
        side="top"
        suppressed={open || (hasGauge && Boolean(budget))}
      >
        <button
          type="button"
          onClick={() => setOpen((current) => !current)}
          aria-label={label}
          aria-expanded={open}
          aria-haspopup="dialog"
          className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[14px] font-medium tabular-nums transition-[background-color,color,transform] duration-150 active:scale-[0.97] ${
            open
              ? "bg-[var(--muted)] text-[var(--foreground)]"
              : nearFull
                ? "text-amber-500 hover:bg-amber-500/10"
                : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]"
          }`}
        >
          {hasGauge ? (
            <>
              <UsageRing share={usedShare} />
              <span>
                {plan.projected && "≈"}
                {usedPercentLabel}
              </span>
            </>
          ) : (
            <History size={16} aria-hidden />
          )}
        </button>
      </Tooltip>

      {open && (
        <div
          role="dialog"
          aria-label={t("contextBudget.agentWindow")}
          style={{ transformOrigin: "bottom right" }}
          className="dt-popup-up absolute bottom-full -right-16 z-50 mb-1.5 max-h-[min(60dvh,520px)] w-[min(332px,calc(100vw-48px))] space-y-3 overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)] bg-[var(--popover)] p-3 text-xs text-[var(--foreground)] shadow-lg"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <span className="shrink-0 font-semibold">
                {t("contextBudget.agentWindow")}
              </span>
              <span
                className="truncate text-[var(--muted-foreground)]"
                title={modelLabel}
              >
                {modelLabel}
                {plan.effort && ` · ${plan.effort}`}
              </span>
            </div>
            {hasGauge && (
              <>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 tabular-nums">
                  <span
                    className={
                      nearFull
                        ? "font-semibold text-amber-700 dark:text-amber-400"
                        : "font-semibold"
                    }
                  >
                    {t("contextBudget.usage", {
                      used: formatTokens(plan.input),
                      total: plan.window.toLocaleString(),
                      percent: usedPercentLabel,
                    })}
                  </span>
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    {estimated
                      ? t("contextBudget.estimated")
                      : t("contextBudget.reported")}
                  </span>
                </div>
                <div className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                  {plan.source &&
                    plan.source !== "global" &&
                    plan.source !== "default" &&
                    (!budget || budget.planned_window) && (
                      <>{t("contextBudget.limited")} · </>
                    )}
                  {plan.source && sources[plan.source]}
                  {plan.unknownWindow &&
                    !plan.source &&
                    t("contextBudget.note.estimatedWindow")}
                </div>
                {rows.length > 0 && (
                  <div
                    aria-hidden
                    className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-[var(--muted)]"
                  >
                    {rows.map(({ label, color, tokens }) => (
                      <div
                        key={label}
                        style={{
                          width: `${Math.min(100, (tokens / plan.window) * 100)}%`,
                          backgroundColor: color,
                        }}
                      />
                    ))}
                  </div>
                )}
              </>
            )}
          </div>

          {hasGauge && (
            <div className="space-y-1.5">
              {rows.map((row, index) => (
                <SegmentRow
                  key={row.label}
                  {...row}
                  share={(row.tokens / plan.window) * 100}
                  bordered={index === rows.length - 1}
                />
              ))}
              {!budget && (
                <p className="text-[11px] text-[var(--muted-foreground)]">
                  {t("contextBudget.draftOnly")}
                </p>
              )}
              {budget && draftTokens > 0 && (
                <p className="text-[11px] text-[var(--muted-foreground)]">
                  {t("contextBudget.draft", {
                    tokens: formatTokens(draftTokens),
                  })}
                </p>
              )}
              {plan.constrained && (
                <p className="text-amber-700 dark:text-amber-400">
                  {t("contextBudget.tight")}
                </p>
              )}
            </div>
          )}

          {budget && (
            <details className="border-t border-[var(--border)] pt-2">
              <summary className="cursor-pointer text-[var(--muted-foreground)]">
                {t("contextBudget.lastRequest")} ·{" "}
                {formatTokens(plan.previousInput)} /{" "}
                {formatTokens(plan.previousWindow)}
              </summary>
              <p className="my-2 break-words text-[11px]">
                {budget.model} ·{" "}
                {budget.calibrated
                  ? t("contextBudget.reported")
                  : t("contextBudget.estimated")}
              </p>
              <div className="space-y-1.5">
                {segments.map((segment) => (
                  <SegmentRow
                    key={segment.key}
                    color={segmentColor(segment.key)}
                    label={t(`contextBudget.segment.${segment.key}`, {
                      defaultValue: segment.key.replace(/_/g, " "),
                    })}
                    tokens={segment.tokens}
                    share={(segment.tokens / plan.previousWindow) * 100}
                  />
                ))}
              </div>
              <div className="mt-2 space-y-1 text-[11px] text-[var(--muted-foreground)]">
                {budget.counter === "heuristic" && (
                  <p>{t("contextBudget.note.heuristicCounter")}</p>
                )}
                {!!budget.deferred_tool_count && (
                  <p>
                    {t("contextBudget.note.deferredTools", {
                      count: budget.deferred_tool_count,
                    })}
                  </p>
                )}
              </div>
            </details>
          )}

          {typeof budget?.task_state === "string" && budget.task_state && (
            <details>
              <summary className="cursor-pointer text-[var(--muted-foreground)]">
                {t("tasks.status")}
              </summary>
              <p className="mt-1 whitespace-pre-wrap break-words">
                {budget.task_state}
              </p>
            </details>
          )}
          {branch && (
            <div className="space-y-2 border-t border-[var(--border)] pt-2">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <button
                  type="button"
                  disabled={!!loading}
                  onClick={() => void run("view")}
                  className="rounded-md px-2 py-1.5 hover:bg-[var(--muted)] disabled:opacity-50"
                >
                  {loading === "view"
                    ? t("Loading…")
                    : t("contextBudget.viewSummary")}
                </button>
                <button
                  type="button"
                  disabled={busy || !!loading}
                  onClick={() => void run("compact")}
                  className="rounded-md border border-[var(--border)] px-2 py-1.5 font-medium hover:bg-[var(--muted)] disabled:opacity-50"
                >
                  {loading === "compact"
                    ? t("contextBudget.compacting")
                    : t("contextBudget.compact")}
                </button>
              </div>
              {error && (
                <p role="alert" className="text-[var(--destructive)]">
                  {error}
                </p>
              )}
              {summary && (
                <div role="status" className="space-y-2">
                  {unchanged && <p>{t("contextBudget.unchanged")}</p>}
                  <p className="text-[11px] text-[var(--muted-foreground)]">
                    {summary.summary
                      ? t("contextBudget.summaryStats", {
                          summarized: summary.summarized_messages,
                          retained: summary.retained_messages,
                        })
                      : t("contextBudget.noSummary")}
                  </p>
                  <p className="whitespace-pre-wrap break-words">
                    {summary.summary}
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
