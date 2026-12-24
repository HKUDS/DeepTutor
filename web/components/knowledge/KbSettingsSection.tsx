"use client";

import { useTranslation } from "react-i18next";
import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Loader2,
  RefreshCw,
  RotateCcw,
  Star,
  Trash2,
} from "lucide-react";
import Modal from "@/components/common/Modal";
import {
  getKbIndexingParams,
  updateKbIndexingParams,
  type KbIndexingParamsStatus,
} from "@/features/knowledge/api/catalog";
import type { TaskState } from "@/hooks/useKnowledgeProgress";
import {
  formatKnowledgeTimestamp,
  isMarginNoteKb,
  kbCanReindex,
  kbEmbeddingLabel,
  kbHasLiveProgress,
  knowledgeBaseRef,
  providerUsesEmbeddingMetadata,
  type KnowledgeBase,
} from "@/lib/knowledge-helpers";
import {
  listWorkspaces,
  previewKnowledgeMove,
  type ChatWorkspaceRegistration,
  type KnowledgeMovePreview,
} from "@/lib/workspaces-api";
import {
  formatParseEngineLabel,
  PARSE_ENGINE_OPTIONS,
  validateIndexingOverridesDraft,
} from "./indexing-params-helpers";

interface KbSettingsSectionProps {
  kb: KnowledgeBase;
  task?: TaskState;
  onReindex?: () => Promise<void>;
  onSetDefault: () => Promise<void>;
  onDelete: () => Promise<void>;
  onMove?: (targetWorkspaceId: string) => Promise<void>;
}

export default function KbSettingsSection({
  kb,
  task,
  onReindex,
  onSetDefault,
  onDelete,
  onMove,
}: KbSettingsSectionProps) {
  const { t } = useTranslation();
  const [workspaces, setWorkspaces] = useState<ChatWorkspaceRegistration[]>([]);
  const [targetWorkspaceId, setTargetWorkspaceId] = useState("");
  const [movePreview, setMovePreview] = useState<KnowledgeMovePreview | null>(
    null,
  );
  const [moveBusy, setMoveBusy] = useState(false);
  const [moveError, setMoveError] = useState<string | null>(null);

  const [paramsStatus, setParamsStatus] =
    useState<KbIndexingParamsStatus | null>(null);
  const [paramsLoading, setParamsLoading] = useState(false);
  const [paramsLoadError, setParamsLoadError] = useState<string | null>(null);
  const [chunkSizeDraft, setChunkSizeDraft] = useState("");
  const [chunkOverlapDraft, setChunkOverlapDraft] = useState("");
  const [parseEngineDraft, setParseEngineDraft] = useState("");
  const [paramsSaving, setParamsSaving] = useState(false);
  const [paramsSaveError, setParamsSaveError] = useState<string | null>(null);
  const [paramsSavedNotice, setParamsSavedNotice] = useState(false);
  const [reindexPromptOpen, setReindexPromptOpen] = useState(false);
  const [reindexBusy, setReindexBusy] = useState(false);

  const sourceId = knowledgeBaseRef(kb);
  const sourceWorkspaceId = sourceId.startsWith("account:kb:")
    ? ""
    : sourceId.startsWith("workspace:")
      ? sourceId.slice("workspace:".length).split(":kb:")[0]
      : null;

  useEffect(() => {
    void listWorkspaces()
      .then(setWorkspaces)
      .catch(() => setWorkspaces([]));
  }, []);

  const meta = kb.metadata || {};
  // A MarginNote library runs no engine and no embedding, and its `path` is
  // a name rather than a folder that exists — reporting the ordinary fields
  // described a pipeline and a directory it never has.
  const isMcp = meta.type === "mcp";
  const isMarginNote = isMarginNoteKb(kb);
  const provider = isMarginNote
    ? t("MarginNote 4")
    : kb.statistics?.rag_provider || "llamaindex";
  const pageIndexProvider =
    isMcp || isMarginNote || !providerUsesEmbeddingMetadata(provider);
  const embeddingLabel = kbEmbeddingLabel(kb, t);
  const created = formatKnowledgeTimestamp(meta.created_at);
  const updated = formatKnowledgeTimestamp(meta.last_updated);
  const lastIndexed = formatKnowledgeTimestamp(meta.last_indexed_at);

  const syncDraftFromStatus = useCallback((status: KbIndexingParamsStatus) => {
    setChunkSizeDraft(
      status.overrides.chunk_size != null
        ? String(status.overrides.chunk_size)
        : "",
    );
    setChunkOverlapDraft(
      status.overrides.chunk_overlap != null
        ? String(status.overrides.chunk_overlap)
        : "",
    );
    setParseEngineDraft(status.overrides.parse_engine || "");
  }, []);

  useEffect(() => {
    if (isMarginNote || isMcp) {
      setParamsStatus(null);
      return;
    }
    let cancelled = false;
    setParamsLoading(true);
    setParamsLoadError(null);
    void getKbIndexingParams(sourceId)
      .then((status) => {
        if (cancelled) return;
        setParamsStatus(status);
        syncDraftFromStatus(status);
      })
      .catch((err) => {
        if (cancelled) return;
        setParamsLoadError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setParamsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isMcp, isMarginNote, sourceId, meta.last_indexed_at, syncDraftFromStatus]);

  const reviewMove = async () => {
    setMoveBusy(true);
    setMoveError(null);
    try {
      setMovePreview(await previewKnowledgeMove(sourceId, targetWorkspaceId));
    } catch (error) {
      setMoveError(error instanceof Error ? error.message : String(error));
    } finally {
      setMoveBusy(false);
    }
  };

  const commitMove = async () => {
    setMoveBusy(true);
    setMoveError(null);
    try {
      await onMove?.(targetWorkspaceId);
    } catch (error) {
      setMoveError(error instanceof Error ? error.message : String(error));
    } finally {
      setMoveBusy(false);
    }
  };

  const globalChunkSize = paramsStatus?.global.chunk_size ?? 512;
  const globalChunkOverlap = paramsStatus?.global.chunk_overlap ?? 50;
  const chunkLimits = paramsStatus
    ? {
        min: paramsStatus.limits.chunk_size_min,
        max: paramsStatus.limits.chunk_size_max,
      }
    : { min: 64, max: 8192 };

  const validation = validateIndexingOverridesDraft(
    {
      chunkSize: chunkSizeDraft,
      chunkOverlap: chunkOverlapDraft,
      parseEngine: parseEngineDraft,
    },
    { chunkSize: globalChunkSize, chunkOverlap: globalChunkOverlap },
    t,
    chunkLimits,
  );

  const savedSizeStr =
    paramsStatus?.overrides.chunk_size != null
      ? String(paramsStatus.overrides.chunk_size)
      : "";
  const savedOverlapStr =
    paramsStatus?.overrides.chunk_overlap != null
      ? String(paramsStatus.overrides.chunk_overlap)
      : "";
  const savedEngineStr = paramsStatus?.overrides.parse_engine || "";
  const hasAnyOverrideDraft =
    chunkSizeDraft.trim() !== "" ||
    chunkOverlapDraft.trim() !== "" ||
    parseEngineDraft.trim() !== "";
  const isParamsDirty =
    !!paramsStatus &&
    (chunkSizeDraft.trim() !== savedSizeStr ||
      chunkOverlapDraft.trim() !== savedOverlapStr ||
      parseEngineDraft.trim() !== savedEngineStr);

  const isIndexingBusy = Boolean(task?.executing) || kbHasLiveProgress(kb);
  const canTriggerReindex =
    Boolean(onReindex) && !kb.read_only && kbCanReindex(kb) && !isIndexingBusy;

  const handleSaveParams = async (explicitReset = false) => {
    if (!paramsStatus) return;
    const payload = explicitReset
      ? { chunk_size: null, chunk_overlap: null, parse_engine: null }
      : validation.overrides;
    if (!explicitReset && validation.error) {
      setParamsSaveError(validation.error);
      return;
    }
    setParamsSaving(true);
    setParamsSaveError(null);
    setParamsSavedNotice(false);
    try {
      const updatedStatus = await updateKbIndexingParams(sourceId, payload);
      setParamsStatus(updatedStatus);
      syncDraftFromStatus(updatedStatus);
      setParamsSavedNotice(true);
      if (updatedStatus.reindex_recommended && canTriggerReindex) {
        setReindexPromptOpen(true);
      }
    } catch (err) {
      setParamsSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setParamsSaving(false);
    }
  };

  const handleConfirmReindex = async () => {
    if (!onReindex) return;
    setReindexBusy(true);
    setParamsSaveError(null);
    try {
      await onReindex();
      setReindexPromptOpen(false);
    } catch (err) {
      setParamsSaveError(err instanceof Error ? err.message : String(err));
      setReindexPromptOpen(false);
    } finally {
      setReindexBusy(false);
    }
  };

  const engineChoices = paramsStatus?.parse_engines?.length
    ? paramsStatus.parse_engines
    : [...PARSE_ENGINE_OPTIONS];

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <div>
          <div className="text-[13px] font-medium text-[var(--foreground)]">
            {t("Overview")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
            {t("Read-only metadata. Use the actions below to manage this KB.")}
          </p>
        </div>

        <dl className="grid gap-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3 sm:grid-cols-2">
          <Field label={t("RAG provider")}>{provider}</Field>
          {!pageIndexProvider && (
            <Field label={t("Embedding")}>{embeddingLabel}</Field>
          )}
          <Field label={t("Created")}>{created || "—"}</Field>
          <Field label={t("Updated")}>{updated || "—"}</Field>
          {!isMcp && !isMarginNote && (
            <Field label={t("Last indexed")}>{lastIndexed || "—"}</Field>
          )}
          {isMcp ? <Field label={t("Source")}>{meta.description}</Field> : isMarginNote
            ? meta.db_path && (
                <Field label={t("Synced store")} className="sm:col-span-2">
                  <span className="font-mono text-[10.5px] text-[var(--muted-foreground)]">
                    {meta.db_path}
                  </span>
                </Field>
              )
            : kb.path && (
                <Field label={t("On-disk path")} className="sm:col-span-2">
                  <span className="font-mono text-[10.5px] text-[var(--muted-foreground)]">
                    {kb.path}
                  </span>
                </Field>
              )}
        </dl>
      </section>

      {!isMcp && !isMarginNote && (
        <section className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="text-[12.5px] font-medium text-[var(--foreground)]">
                {t("Chunking & parsing")}
              </div>
              <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
                {t(
                  "Override chunk size, overlap, and document parser for this knowledge base. Leave fields empty to inherit global defaults.",
                )}
              </p>
            </div>
            {paramsStatus?.supported &&
              !kb.read_only &&
              (hasAnyOverrideDraft ||
                Object.keys(paramsStatus.overrides).length > 0) && (
                <button
                  type="button"
                  disabled={paramsSaving}
                  onClick={() => {
                    if (Object.keys(paramsStatus.overrides).length > 0) {
                      void handleSaveParams(true);
                    } else {
                      setChunkSizeDraft("");
                      setChunkOverlapDraft("");
                      setParseEngineDraft("");
                      setParamsSavedNotice(false);
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-50"
                >
                  <RotateCcw className="h-3 w-3" />
                  {t("Reset to global defaults")}
                </button>
              )}
          </div>

          {paramsLoading && !paramsStatus ? (
            <div className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t("Loading indexing parameters...")}
            </div>
          ) : paramsLoadError ? (
            <p role="alert" className="text-[11.5px] text-red-600">
              {paramsLoadError}
            </p>
          ) : paramsStatus && !paramsStatus.supported ? (
            <p className="text-[11.5px] text-[var(--muted-foreground)]">
              {t(
                "Per-knowledge-base chunking and parsing overrides are only available for LlamaIndex knowledge bases.",
              )}
            </p>
          ) : paramsStatus ? (
            <>
              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                    {t("Chunk size")}
                  </label>
                  <input
                    type="number"
                    min={chunkLimits.min}
                    max={chunkLimits.max}
                    value={chunkSizeDraft}
                    onChange={(event) => {
                      setChunkSizeDraft(event.target.value);
                      setParamsSavedNotice(false);
                      setParamsSaveError(null);
                    }}
                    disabled={kb.read_only || paramsSaving}
                    placeholder={t("Default ({{value}})", {
                      value: paramsStatus.global.chunk_size,
                    })}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none transition-colors focus:border-[var(--foreground)]/25 disabled:opacity-50"
                  />
                  <p className="mt-1 text-[10.5px] text-[var(--muted-foreground)]">
                    {t("Effective: {{value}}", {
                      value:
                        validation.overrides.chunk_size ??
                        paramsStatus.global.chunk_size,
                    })}
                  </p>
                </div>

                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                    {t("Chunk overlap")}
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={
                      (validation.overrides.chunk_size ??
                        paramsStatus.global.chunk_size) - 1
                    }
                    value={chunkOverlapDraft}
                    onChange={(event) => {
                      setChunkOverlapDraft(event.target.value);
                      setParamsSavedNotice(false);
                      setParamsSaveError(null);
                    }}
                    disabled={kb.read_only || paramsSaving}
                    placeholder={t("Default ({{value}})", {
                      value: paramsStatus.global.chunk_overlap,
                    })}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none transition-colors focus:border-[var(--foreground)]/25 disabled:opacity-50"
                  />
                  <p className="mt-1 text-[10.5px] text-[var(--muted-foreground)]">
                    {t("Effective: {{value}}", {
                      value: Math.min(
                        validation.overrides.chunk_overlap ??
                          paramsStatus.global.chunk_overlap,
                        Math.max(
                          0,
                          (validation.overrides.chunk_size ??
                            paramsStatus.global.chunk_size) - 1,
                        ),
                      ),
                    })}
                  </p>
                </div>

                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                    {t("Document parser")}
                  </label>
                  <select
                    value={parseEngineDraft}
                    onChange={(event) => {
                      setParseEngineDraft(event.target.value);
                      setParamsSavedNotice(false);
                      setParamsSaveError(null);
                    }}
                    disabled={kb.read_only || paramsSaving}
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none transition-colors focus:border-[var(--foreground)]/25 disabled:opacity-50"
                  >
                    <option value="">
                      {t("Use global default ({{engine}})", {
                        engine: formatParseEngineLabel(
                          paramsStatus.global.parse_engine,
                          t,
                        ),
                      })}
                    </option>
                    {engineChoices.map((engineId) => {
                      const readiness =
                        paramsStatus.parse_engine_readiness?.[engineId];
                      const notReadySuffix =
                        readiness && !readiness.ready
                          ? ` (${
                              readiness.reason === "package_missing"
                                ? t("Not installed")
                                : t("Not ready")
                            })`
                          : "";
                      return (
                        <option key={engineId} value={engineId}>
                          {formatParseEngineLabel(engineId, t)}
                          {notReadySuffix}
                        </option>
                      );
                    })}
                  </select>
                  <p className="mt-1 text-[10.5px] text-[var(--muted-foreground)]">
                    {t("Effective: {{value}}", {
                      value: formatParseEngineLabel(
                        parseEngineDraft || paramsStatus.global.parse_engine,
                        t,
                      ),
                    })}
                  </p>
                  {(() => {
                    const effectiveEngine =
                      parseEngineDraft || paramsStatus.global.parse_engine;
                    const readiness =
                      paramsStatus.parse_engine_readiness?.[effectiveEngine];
                    if (!readiness || readiness.ready || !readiness.message)
                      return null;
                    return (
                      <p
                        role="alert"
                        className="mt-1 text-[11px] text-amber-700 dark:text-amber-300"
                      >
                        {readiness.message}
                      </p>
                    );
                  })()}
                </div>
              </div>

              {(validation.error || paramsSaveError) && (
                <p role="alert" className="text-[11.5px] text-red-600">
                  {paramsSaveError || validation.error}
                </p>
              )}

              {paramsStatus.reindex_recommended && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                  <span className="flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>
                      {paramsStatus.published
                        ? t(
                            "The current index was built with chunk size {{size}} / overlap {{overlap}}. Incremental uploads keep those published parameters until you re-index.",
                            {
                              size: paramsStatus.published.chunk_size,
                              overlap: paramsStatus.published.chunk_overlap,
                            },
                          )
                        : t(
                            "Indexing parameters changed since this knowledge base was indexed. Re-index to apply the new settings across all documents.",
                          )}
                    </span>
                  </span>
                  {canTriggerReindex && (
                    <button
                      type="button"
                      disabled={reindexBusy}
                      onClick={() => void handleConfirmReindex()}
                      className="inline-flex shrink-0 items-center gap-1 rounded-md border border-amber-300 bg-amber-100/80 px-2.5 py-1 text-[11.5px] font-medium text-amber-900 transition-colors hover:bg-amber-200/70 disabled:opacity-50 dark:border-amber-800 dark:bg-amber-900/40 dark:text-amber-100 dark:hover:bg-amber-900/60"
                    >
                      {reindexBusy ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3 w-3" />
                      )}
                      {t("Re-index now")}
                    </button>
                  )}
                </div>
              )}

              {!kb.read_only && (
                <div className="flex flex-wrap items-center gap-2.5">
                  <button
                    type="button"
                    disabled={
                      paramsSaving || !isParamsDirty || Boolean(validation.error)
                    }
                    onClick={() => void handleSaveParams(false)}
                    className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {paramsSaving && (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    )}
                    {t("Save parameters")}
                  </button>
                  {paramsSavedNotice && !isParamsDirty && (
                    <span className="inline-flex items-center gap-1 text-[11.5px] text-emerald-600 dark:text-emerald-400">
                      <Check className="h-3.5 w-3.5" />
                      {t("Saved")}
                    </span>
                  )}
                </div>
              )}
            </>
          ) : null}
        </section>
      )}

      <section className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
        <div>
          <div className="text-[12.5px] font-medium text-[var(--foreground)]">
            {t("Default knowledge base")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
            {t("The default KB is selected automatically in chat & partners.")}
          </p>
        </div>
        {kb.is_default ? (
          <span className="inline-flex items-center gap-1.5 rounded-md bg-amber-100 px-2.5 py-1 text-[12px] font-medium text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
            <Star className="h-3 w-3" fill="currentColor" />
            {t("Currently default")}
          </span>
        ) : (
          <button
            type="button"
            onClick={() => void onSetDefault()}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
          >
            <Star className="h-3 w-3" />
            {t("Set as default")}
          </button>
        )}
      </section>

      {!kb.read_only && onMove && sourceWorkspaceId !== null && (
        <section className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
          <div>
            <div className="text-[12.5px] font-medium text-[var(--foreground)]">
              {t("Move knowledge base")}
            </div>
            <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
              {t(
                "Move this knowledge base with its documents, settings, and indexes. Existing workspace assignments are updated.",
              )}
            </p>
          </div>
          <select
            value={targetWorkspaceId}
            onChange={(event) => {
              setTargetWorkspaceId(event.target.value);
              setMovePreview(null);
            }}
            disabled={moveBusy}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12px]"
          >
            <option value="" disabled={sourceWorkspaceId === ""}>
              {t("Account library")}
            </option>
            {workspaces
              .filter(
                (row) =>
                  row.kind === "workspace" &&
                  !row.archived &&
                  row.status === "ready" &&
                  row.workspace_id !== sourceWorkspaceId,
              )
              .map((row) => (
                <option key={row.workspace_id} value={row.workspace_id}>
                  {row.display_name}
                </option>
              ))}
          </select>
          <button
            type="button"
            disabled={moveBusy || targetWorkspaceId === sourceWorkspaceId}
            onClick={() => void reviewMove()}
            className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] disabled:opacity-50"
          >
            {t("Review move")}
          </button>
          {movePreview && (
            <div className="space-y-2 text-[11.5px] text-[var(--muted-foreground)]">
              <p>
                {t("{{count}} files · {{bytes}} bytes", {
                  count: movePreview.files,
                  bytes: movePreview.bytes,
                })}
              </p>
              {movePreview.assignments.length > 0 && (
                <p>
                  {t("Assignments updated: {{names}}", {
                    names: movePreview.assignments
                      .map((row) => row.display_name)
                      .join(", "),
                  })}
                </p>
              )}
              {movePreview.blockers.map((blocker) => (
                <p key={blocker} role="alert" className="text-red-600">
                  {blocker}
                </p>
              ))}
              {movePreview.blockers.length === 0 && (
                <button
                  type="button"
                  disabled={moveBusy}
                  onClick={() => void commitMove()}
                  className="inline-flex items-center gap-1 rounded-md bg-[var(--primary)] px-2.5 py-1 text-white disabled:opacity-50"
                >
                  <ArrowRight className="h-3 w-3" />
                  {t("Move knowledge base")}
                </button>
              )}
            </div>
          )}
          {moveError && (
            <p role="alert" className="text-[11.5px] text-red-600">
              {moveError}
            </p>
          )}
        </section>
      )}

      <section className="space-y-3 rounded-lg border border-red-200 bg-red-50/40 p-3 dark:border-red-900/60 dark:bg-red-950/15">
        <div>
          <div className="text-[12.5px] font-medium text-red-700 dark:text-red-300">
            {t("Danger zone")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-red-700/80 dark:text-red-300/80">
            {isMcp ? t("Removing this mount keeps the MCP server and its data.") : isMarginNote
              ? t(
                  "Deleting this library removes its synced objects and unpairs every device. Nothing in MarginNote 4 itself is touched.",
                )
              : t(
                  "Deleting a knowledge base permanently removes its raw documents and index versions.",
                )}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void onDelete()}
          className="inline-flex items-center gap-1.5 rounded-md border border-red-300 bg-red-50 px-2.5 py-1 text-[12px] font-medium text-red-700 transition-colors hover:bg-red-100 dark:border-red-900 dark:bg-red-950/30 dark:text-red-300 dark:hover:bg-red-950/50"
        >
          <Trash2 className="h-3 w-3" />
          {t("Delete knowledge base")}
        </button>
      </section>

      <Modal
        isOpen={reindexPromptOpen}
        onClose={() => {
          if (!reindexBusy) setReindexPromptOpen(false);
        }}
        title={t("Re-index knowledge base?")}
        titleIcon={<RefreshCw size={15} />}
        width="sm"
        closeOnBackdrop={!reindexBusy}
        closeOnEscape={!reindexBusy}
        footer={
          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              disabled={reindexBusy}
              onClick={() => setReindexPromptOpen(false)}
              className="rounded-md px-3 py-1.5 text-[12.5px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
            >
              {t("Later")}
            </button>
            <button
              type="button"
              disabled={reindexBusy}
              onClick={() => void handleConfirmReindex()}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-3.5 py-1.5 text-[12.5px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              {reindexBusy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              {t("Re-index now")}
            </button>
          </div>
        }
      >
        <div className="space-y-2 px-5 py-4 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
          <p>
            {t(
              "Your new chunking and parsing parameters have been saved. Existing documents and incremental uploads keep the currently published parameters until the index is rebuilt.",
            )}
          </p>
          <p>{t("Would you like to rebuild the index now?")}</p>
        </div>
      </Modal>
    </div>
  );
}

function Field({
  label,
  children,
  className = "",
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={className}>
      <dt className="text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted-foreground)]">
        {label}
      </dt>
      <dd className="mt-1 text-[12.5px] text-[var(--foreground)]">
        {children}
      </dd>
    </div>
  );
}
