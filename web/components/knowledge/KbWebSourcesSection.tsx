"use client";

import Tooltip from "@/shared/ui/Tooltip";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useTranslation } from "react-i18next";
import {
  Ban,
  Globe,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
} from "lucide-react";
import {
  cancelWebSourceSync,
  addWebSource,
  listWebSources,
  removeWebSource,
  retryWebSourceSync,
  updateWebSourceSchedule,
  listWebSourceSyncJobs,
  type WebSource,
  type WebSourceSyncJob,
} from "@/features/knowledge/api/sources";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";
import type { SourceChange } from "@/features/knowledge/model/source-change";
import { formatKnowledgeTimestamp } from "@/lib/knowledge-helpers";
import {
  DEFAULT_CRAWL_DEPTH,
  MAX_CRAWL_DEPTH,
  MIN_CRAWL_DEPTH,
  parseCrawlDepth,
} from "@/lib/source-input";

import { SourceChangeNotices, useSourceChanges } from "./SourceChanges";
import {
  RemoveSourceDialog,
  SourceError,
  SourceFieldError,
} from "./SourceFeedback";
import { SourceSyncSummary, useSourceSync, type SourceSyncProps } from "./SourceSync";

export default function KbWebSourcesSection(props: SourceSyncProps) {
  const { kbName } = props;
  const { t } = useTranslation();
  const [sources, setSources] = useState<WebSource[]>([]);
  const [jobs, setJobs] = useState<WebSourceSyncJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [urlInput, setUrlInput] = useState("");
  // Kept as typed, so clearing the field or going out of range is not rewritten.
  const [depthInput, setDepthInput] = useState(String(DEFAULT_CRAWL_DEPTH));
  const [depthInvalid, setDepthInvalid] = useState(false);
  const depthRef = useRef<HTMLInputElement>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [busySource, setBusySource] = useState<string | null>(null);
  const [removing, setRemoving] = useState<WebSource | null>(null);
  const [intervalInputs, setIntervalInputs] = useState<Record<string, number>>(
    {},
  );

  const readSources = useCallback(async () => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15_000);
    try {
      const [nextSources, nextJobs] = await Promise.all([
        listWebSources(kbName, { signal: controller.signal }),
        listWebSourceSyncJobs(kbName, { signal: controller.signal }),
      ]);
      setSources(nextSources);
      setJobs(nextJobs);
      return nextSources;
    } finally {
      clearTimeout(timeout);
    }
  }, [kbName]);

  /** Resolves to null when the list could not be read. */
  const refresh = useCallback(async () => {
    try {
      const list = await readSources();
      setError(null);
      return list;
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setError("Timed out loading web sources. Click retry.");
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
      return null;
    } finally {
      setLoading(false);
    }
  }, [readSources]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const hasActiveJob = jobs.some(
      (job) => job.state === "running" || job.state === "pending",
    );
    if (!hasActiveJob) return;
    const timer = setInterval(() => void refresh(), 5_000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  const changes = useSourceChanges(readSources);
  const { syncing, blocked, handleSync, checkChange, snapshot } = useSourceSync(
    "web", props, sources, refresh, setError, changes,
  );

  const resetForm = () => {
    setUrlInput("");
    setDepthInput(String(DEFAULT_CRAWL_DEPTH));
    setShowForm(false);
  };

  const clearFormErrors = () => {
    setFormError(null);
    setDepthInvalid(false);
  };

  const handleAdd = async (event: FormEvent) => {
    event.preventDefault();
    const url = urlInput.trim();
    if (!url || blocked || submitting) return;
    clearFormErrors();
    const maxDepth = parseCrawlDepth(depthInput);
    if (maxDepth === null) {
      setDepthInvalid(true);
      depthRef.current?.focus();
      return;
    }
    const change: SourceChange<WebSource> = {
      action: "add",
      name: url,
      isSame: (source) => source.url === url,
      hasSettings: (source) => source.max_depth === maxDepth,
    };
    setSubmitting(true);
    setError(null);
    changes.dismiss(change.name);
    try {
      await addWebSource(kbName, { url, max_depth: maxDepth });
      resetForm();
      changes.settleAdd(change, await refresh());
    } catch (err) {
      if (err instanceof OutcomeUnknownError) {
        // Keep what was typed unless the source turns up.
        if ((await checkChange(change)) === "confirmed") resetForm();
      } else {
        setFormError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setSubmitting(false);
    }
  };

  const withSourceAction = async (id: string, action: () => Promise<void>) => {
    setBusySource(id);
    setError(null);
    try {
      await action();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusySource(null);
    }
  };

  const handleScheduleChange = (
    source: WebSource,
    autoSyncEnabled: boolean,
    syncIntervalHours: number,
  ) => {
    const interval = Math.min(168, Math.max(1, syncIntervalHours || 24));
    setIntervalInputs((current) => ({ ...current, [source.id]: interval }));
    return withSourceAction(source.id, async () => {
      await updateWebSourceSchedule(kbName, source.id, {
        auto_sync_enabled: autoSyncEnabled,
        sync_interval_hours: interval,
      });
    });
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-10">
        {error ? (
          <>
            <p className="text-[12px] text-red-600 dark:text-red-400">
              {error}
            </p>
            <button
              type="button"
              onClick={() => {
                setError(null);
                setLoading(true);
                void refresh();
              }}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
            >
              <RefreshCw className="h-3 w-3" />
              {t("Retry")}
            </button>
          </>
        ) : (
          <Loader2 className="h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
        )}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="text-[13px] font-medium text-[var(--foreground)]">
            {t("Web Sources")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
            {t(
              "Crawl a documentation website on demand with bounded depth and page limits.",
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleSync()}
            disabled={blocked || !sources.some((source) => source.enabled)}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] disabled:opacity-50"
          >
            {syncing ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <RefreshCw className="h-3 w-3" />
            )}
            {syncing ? t("Syncing…") : t("Sync now")}
          </button>
          <button
            type="button"
            disabled={blocked}
            onClick={() => {
              clearFormErrors();
              setShowForm((v) => !v);
            }}
            className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
          >
            <Plus className="h-3 w-3" />
            {t("Add source")}
          </button>
        </div>
      </div>

      <SourceSyncSummary snapshot={snapshot} />

      {error && <SourceError message={error} />}

      <SourceChangeNotices
        notices={changes.notices}
        onCheck={(change) => void checkChange(change)}
        onDismiss={changes.dismiss}
      />

      {showForm && (
        <form
          noValidate
          onSubmit={(event) => void handleAdd(event)}
          className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3"
        >
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-[var(--muted-foreground)]">
              {t("Documentation URL")}
            </span>
            <input
              type="url"
              value={urlInput}
              onChange={(e) => {
                setUrlInput(e.target.value);
                setFormError(null);
              }}
              placeholder={t("https://docs.deeptutor.info/")}
              className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
            />
          </label>
          <div>
            <label className="block">
              <span className="mb-1 block text-[11px] font-medium text-[var(--muted-foreground)]">
                {t("Max crawl depth")}
              </span>
              <input
                ref={depthRef}
                type="number"
                min={MIN_CRAWL_DEPTH}
                max={MAX_CRAWL_DEPTH}
                step={1}
                value={depthInput}
                onChange={(e) => {
                  setDepthInput(e.target.value);
                  clearFormErrors();
                }}
                aria-invalid={depthInvalid || undefined}
                aria-describedby={
                  depthInvalid
                    ? "web-source-depth-hint web-source-depth-error"
                    : "web-source-depth-hint"
                }
                className="w-24 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </label>
            <p
              id="web-source-depth-hint"
              className="mt-0.5 text-[10px] text-[var(--muted-foreground)]"
            >
              {t(
                "{{min}} to {{max}}. Higher values follow links further from the start page.",
                { min: MIN_CRAWL_DEPTH, max: MAX_CRAWL_DEPTH },
              )}
            </p>
            {depthInvalid && (
              <SourceFieldError
                id="web-source-depth-error"
                message={t("Enter a whole number from {{min}} to {{max}}.", {
                  min: MIN_CRAWL_DEPTH,
                  max: MAX_CRAWL_DEPTH,
                })}
              />
            )}
          </div>
          {formError && <SourceError message={formError} />}
          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={blocked || submitting || !urlInput.trim()}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {submitting && <Loader2 className="h-3 w-3 animate-spin" />}
              {t("Add")}
            </button>
            <button
              type="button"
              onClick={() => {
                clearFormErrors();
                setShowForm(false);
              }}
              className="rounded-md px-3 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
            >
              {t("Cancel")}
            </button>
          </div>
        </form>
      )}

      {sources.length === 0 ? (
        <div className="rounded-lg border border-dashed border-[var(--border)] py-8 text-center">
          <Globe className="mx-auto mb-2 h-6 w-6 text-[var(--muted-foreground)]" />
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {t('No web sources yet. Click "Add source" to crawl a doc site.')}
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {sources.map((src) => (
            <WebSourceCard
              key={src.id}
              source={src}
              job={jobs.find((job) => job.source_id === src.id)}
              busy={blocked || busySource === src.id}
              intervalValue={intervalInputs[src.id] ?? src.sync_interval_hours}
              onIntervalInput={(hours) =>
                setIntervalInputs((current) => ({
                  ...current,
                  [src.id]: hours,
                }))
              }
              onScheduleChange={(autoSync, hours) =>
                void handleScheduleChange(src, autoSync, hours)
              }
              onCancel={() =>
                void withSourceAction(src.id, () =>
                  cancelWebSourceSync(kbName, src.id),
                )
              }
              onRetry={() =>
                void withSourceAction(src.id, () =>
                  retryWebSourceSync(kbName, src.id),
                )
              }
              onRemove={() => setRemoving(src)}
            />
          ))}
        </div>
      )}

      {removing && (
        <RemoveSourceDialog
          name={removing.url}
          onRemove={async () => {
            setError(null);
            changes.dismiss(removing.url);
            await removeWebSource(kbName, removing.id);
            // Gone even if the list cannot be reloaded to show it.
            setSources((current) =>
              current.filter((source) => source.id !== removing.id),
            );
            await refresh();
          }}
          onUnknown={() =>
            void checkChange({
              action: "remove",
              name: removing.url,
              sourceId: removing.id,
            })
          }
          onClose={() => setRemoving(null)}
        />
      )}
    </div>
  );
}

function WebSourceCard({
  source,
  job,
  busy,
  intervalValue,
  onIntervalInput,
  onScheduleChange,
  onCancel,
  onRetry,
  onRemove,
}: {
  source: WebSource;
  job?: WebSourceSyncJob;
  busy: boolean;
  intervalValue: number;
  onIntervalInput: (hours: number) => void;
  onScheduleChange: (enabled: boolean, interval: number) => void;
  onCancel: () => void;
  onRetry: () => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const statusColor =
    source.last_sync_status === "success"
      ? "text-emerald-600 dark:text-emerald-400"
      : source.last_sync_status === "error"
        ? "text-red-600 dark:text-red-400"
        : "text-[var(--muted-foreground)]";
  const lastSync = formatKnowledgeTimestamp(source.last_synced_at);
  const jobColor =
    job?.state === "running"
      ? "text-blue-600 dark:text-blue-400"
      : job?.state === "error" || job?.state === "interrupted"
        ? "text-red-600 dark:text-red-400"
        : job?.state === "cancelled"
          ? "text-amber-600 dark:text-amber-400"
          : "text-[var(--muted-foreground)]";
  const nextRun =
    job?.state === "pending" && job.next_run_at
      ? new Date(job.next_run_at).toLocaleString()
      : "";

  return (
    <div className="flex items-start justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)]" />
          <span className="truncate text-[12.5px] font-medium text-[var(--foreground)]">
            {source.url}
          </span>
        </div>
        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-[var(--muted-foreground)]">
          <span>
            {t("Depth")}: {source.max_depth}
          </span>
          <span className={statusColor}>
            {t("Status")}: {source.last_sync_status}
          </span>
          {source.page_count > 0 && (
            <span>
              {t("Pages")}: {source.page_count}
            </span>
          )}
          {source.bilingual_pairings && source.bilingual_pairings.length > 0 && (
            <span
              className="font-medium text-emerald-600 dark:text-emerald-400"
              title={source.bilingual_pairings
                .map(
                  (p) =>
                    `${p.source_lang.toUpperCase()} ↔ ${p.target_lang.toUpperCase()}: ${p.source_url} ↔ ${p.target_url}`,
                )
                .join("\n")}
            >
              {t("Bilingual pairs")}: {source.bilingual_pairings.length}
            </span>
          )}
          {lastSync && (
            <span>
              {t("Synced")}: {lastSync}
            </span>
          )}
          {job && (
            <span className={jobColor}>
              {t("Schedule")}: {t(job.state === "interrupted" ? "Interrupted" : job.state)}
            </span>
          )}
          {nextRun && <span>{t("Next run")}: {nextRun}</span>}
          {job?.cancel_requested && <span>{t("Cancelling…")}</span>}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <label className="inline-flex items-center gap-1.5 text-[11px]">
            <input
              type="checkbox"
              checked={source.auto_sync_enabled}
              disabled={busy}
              onChange={(event) =>
                onScheduleChange(event.target.checked, intervalValue)
              }
              aria-label={t("Automatic sync")}
            />
            {t("Automatic sync")}
          </label>
          <label className="inline-flex items-center gap-1.5 text-[11px]">
            <span>{t("Interval hours")}</span>
            <input
              type="number"
              min={1}
              max={168}
              value={intervalValue}
              disabled={busy || !source.auto_sync_enabled}
              onChange={(event) => onIntervalInput(Number(event.target.value) || 24)}
              onBlur={(event) =>
                onScheduleChange(
                  source.auto_sync_enabled,
                  Number(event.target.value) || 24,
                )
              }
              className="w-16 rounded-md border border-[var(--border)] bg-[var(--card)] px-1.5 py-1 text-[11px] text-[var(--foreground)] outline-none focus:border-[var(--primary)] disabled:opacity-50"
              aria-label={t("Interval hours")}
            />
          </label>
        </div>
        {source.last_sync_error && (
          <p className="mt-1 text-[11px] text-red-600 dark:text-red-400">
            {source.last_sync_error}
          </p>
        )}
        {job?.error && (
          <p className="mt-1 text-[11px] text-red-600 dark:text-red-400">
            {job.error}
          </p>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {job?.state === "running" || job?.state === "pending" ? (
          <Tooltip label={t("Cancel sync")} side="top">
            <button
              type="button"
              onClick={onCancel}
              disabled={busy}
              aria-label={t("Cancel sync")}
              className="rounded-md p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-red-600 disabled:opacity-50"
            >
              <Ban className="h-3.5 w-3.5" />
            </button>
          </Tooltip>
        ) : (
          <Tooltip label={t("Retry sync")} side="top">
            <button
              type="button"
              onClick={onRetry}
              disabled={busy || !source.enabled || !source.auto_sync_enabled}
              aria-label={t("Retry sync")}
              className="rounded-md p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          </Tooltip>
        )}
        <Tooltip label={t("Remove source")} side="top">
          <button
            type="button"
            disabled={busy}
            onClick={onRemove}
            aria-label={t("Remove source")}
            className="shrink-0 rounded-md p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-red-600"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </Tooltip>
      </div>
    </div>
  );
}
