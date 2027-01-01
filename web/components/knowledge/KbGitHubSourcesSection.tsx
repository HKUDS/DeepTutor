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
import { Github, Loader2, Plus, RefreshCw, Trash2 } from "lucide-react";
import {
  addGitHubSource,
  listGitHubSources,
  removeGitHubSource,
  type GitHubSource,
} from "@/features/knowledge/api/sources";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";
import type { SourceChange } from "@/features/knowledge/model/source-change";
import { formatKnowledgeTimestamp } from "@/lib/knowledge-helpers";
import { gitHubRepoName, isGitHubRepo } from "@/lib/source-input";

import { SourceChangeNotices, useSourceChanges } from "./SourceChanges";
import {
  RemoveSourceDialog,
  SourceError,
  SourceFieldError,
} from "./SourceFeedback";
import { SourceSyncSummary, useSourceSync, type SourceSyncProps } from "./SourceSync";

const sourceName = (source: Pick<GitHubSource, "repo" | "branch" | "path">) =>
  [`${source.repo}@${source.branch}`, source.path].filter(Boolean).join(" · ");

export default function KbGitHubSourcesSection(props: SourceSyncProps) {
  const { kbName } = props;
  const { t } = useTranslation();
  const [sources, setSources] = useState<GitHubSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Inline form state
  const [repoInput, setRepoInput] = useState("");
  const [branchInput, setBranchInput] = useState("main");
  const [pathInput, setPathInput] = useState("");
  const [globInput, setGlobInput] = useState("*.md");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [repoInvalid, setRepoInvalid] = useState(false);
  const repoRef = useRef<HTMLInputElement>(null);

  const [removing, setRemoving] = useState<GitHubSource | null>(null);

  const readSources = useCallback(async () => {
    const list = await listGitHubSources(kbName);
    setSources(list);
    return list;
  }, [kbName]);

  /** Resolves to null when the list could not be read. */
  const refresh = useCallback(async () => {
    try {
      return await readSources();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    } finally {
      setLoading(false);
    }
  }, [readSources]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const changes = useSourceChanges(readSources);
  const { syncing, blocked, handleSync, checkChange, snapshot } = useSourceSync(
    "github", props, sources, refresh, setError, changes,
  );

  const resetForm = () => {
    setRepoInput("");
    setBranchInput("main");
    setPathInput("");
    setGlobInput("*.md");
    setShowForm(false);
  };

  const clearFormErrors = () => {
    setFormError(null);
    setRepoInvalid(false);
  };

  const handleAdd = async (event: FormEvent) => {
    event.preventDefault();
    const repo = repoInput.trim();
    if (!repo || blocked || submitting) return;
    clearFormErrors();
    if (!isGitHubRepo(repo)) {
      setRepoInvalid(true);
      repoRef.current?.focus();
      return;
    }
    const branch = branchInput.trim() || "main";
    const path = pathInput.trim();
    const glob = globInput.trim() || "*.md";
    const stored = gitHubRepoName(repo);
    const change: SourceChange<GitHubSource> = {
      action: "add",
      name: sourceName({ repo: stored, branch, path }),
      isSame: (source) =>
        source.repo === stored &&
        source.branch === branch &&
        source.path === path,
      hasSettings: (source) => source.glob === glob,
    };
    setSubmitting(true);
    setError(null);
    changes.dismiss(change.name);
    try {
      await addGitHubSource(kbName, { repo, branch, path, glob });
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

  if (loading) {
    return (
      <div className="flex items-center justify-center py-10">
        <Loader2 className="h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* Header row */}
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="text-[13px] font-medium text-[var(--foreground)]">
            {t("GitHub Sources")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
            {t(
              "Track docs, code, and supported files from a GitHub repo. DeepTutor auto-syncs daily; you can also trigger a sync manually.",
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

      {/* Add form */}
      {showForm && (
        <form
          noValidate
          onSubmit={(event) => void handleAdd(event)}
          className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3"
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField
              label={t("Repo (owner/name)")}
              errorId="github-source-repo-error"
              error={
                repoInvalid
                  ? t(
                      "Enter a repository as owner/name, such as HKUDS/DeepTutor, or its GitHub URL.",
                    )
                  : undefined
              }
            >
              <input
                ref={repoRef}
                type="text"
                value={repoInput}
                onChange={(e) => {
                  setRepoInput(e.target.value);
                  clearFormErrors();
                }}
                aria-invalid={repoInvalid || undefined}
                aria-describedby={
                  repoInvalid ? "github-source-repo-error" : undefined
                }
                placeholder={t("e.g. HKUDS/DeepTutor")}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
            <FormField label={t("Branch")}>
              <input
                type="text"
                value={branchInput}
                onChange={(e) => {
                  setBranchInput(e.target.value);
                  setFormError(null);
                }}
                placeholder={t("main")}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
            <FormField
              label={t("Path prefix")}
              help={t("e.g. docs/ — leave empty for root")}
            >
              <input
                type="text"
                value={pathInput}
                onChange={(e) => {
                  setPathInput(e.target.value);
                  setFormError(null);
                }}
                placeholder={t("docs/")}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
            <FormField
              label={t("Glob pattern")}
              help={t(
                "Comma-separated patterns (e.g. *.md,*.py,*.pdf). Use * for all supported non-image files.",
              )}
            >
              <div className="space-y-1.5">
                <input
                  type="text"
                  value={globInput}
                  onChange={(e) => {
                    setGlobInput(e.target.value);
                    setFormError(null);
                  }}
                  placeholder={t("*.md")}
                  className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
                />
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setGlobInput("*.md")}
                    className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors ${
                      globInput.trim() === "*.md"
                        ? "border-[var(--primary)] bg-[var(--primary)]/10 text-[var(--primary)]"
                        : "border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                    }`}
                  >
                    {t("Markdown (*.md)")}
                  </button>
                  <button
                    type="button"
                    onClick={() => setGlobInput("*")}
                    className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors ${
                      globInput.trim() === "*"
                        ? "border-[var(--primary)] bg-[var(--primary)]/10 text-[var(--primary)]"
                        : "border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                    }`}
                  >
                    {t("All supported non-image files (*)")}
                  </button>
                </div>
              </div>
            </FormField>
          </div>
          {formError && <SourceError message={formError} />}
          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={blocked || submitting || !repoInput.trim()}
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

      {/* Source list */}
      {sources.length === 0 ? (
        <div className="rounded-lg border border-dashed border-[var(--border)] py-8 text-center">
          <Github className="mx-auto mb-2 h-6 w-6 text-[var(--muted-foreground)]" />
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {t('No GitHub sources yet. Click "Add source" to track a repo.')}
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {sources.map((src) => (
            <SourceCard
              key={src.id}
              source={src}
              busy={blocked}
              onRemove={() => setRemoving(src)}
            />
          ))}
        </div>
      )}

      {removing && (
        <RemoveSourceDialog
          name={sourceName(removing)}
          onRemove={async () => {
            setError(null);
            changes.dismiss(sourceName(removing));
            await removeGitHubSource(kbName, removing.id);
            // Gone even if the list cannot be reloaded to show it.
            setSources((current) =>
              current.filter((source) => source.id !== removing.id),
            );
            await refresh();
          }}
          onUnknown={() =>
            void checkChange({
              action: "remove",
              name: sourceName(removing),
              sourceId: removing.id,
            })
          }
          onClose={() => setRemoving(null)}
        />
      )}
    </div>
  );
}

function SourceCard({
  busy,
  source,
  onRemove,
}: {
  busy: boolean;
  source: GitHubSource;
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

  return (
    <div className="flex items-start justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <Github className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)]" />
          <span className="truncate text-[12.5px] font-medium text-[var(--foreground)]">
            {source.repo}
          </span>
          <span className="shrink-0 text-[10.5px] text-[var(--muted-foreground)]">
            @{source.branch}
          </span>
        </div>
        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-[var(--muted-foreground)]">
          <span>
            {t("Path")}: <code className="font-mono">{source.path || "/"}</code>
          </span>
          <span>
            {t("Glob")}: <code className="font-mono">{source.glob}</code>
          </span>
          <span className={statusColor}>
            {t("Status")}: {source.last_sync_status}
          </span>
          {source.files_synced > 0 && (
            <span>
              {t("Files")}: {source.files_synced}
            </span>
          )}
          {lastSync && (
            <span>
              {t("Synced")}: {lastSync}
            </span>
          )}
        </div>
        {source.last_sync_error && (
          <p className="mt-1 text-[11px] text-red-600 dark:text-red-400">
            {source.last_sync_error}
          </p>
        )}
        {!source.last_sync_error && source.last_sync_warning && (
          <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
            {source.last_sync_warning}
          </p>
        )}
      </div>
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
  );
}

function FormField({
  label,
  help,
  error,
  errorId,
  children,
}: {
  label: string;
  help?: string;
  error?: string;
  errorId?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label className="block">
        <span className="mb-1 block text-[11px] font-medium text-[var(--muted-foreground)]">
          {label}
        </span>
        {children}
        {help && (
          <span className="mt-0.5 block text-[10px] text-[var(--muted-foreground)]">
            {help}
          </span>
        )}
      </label>
      {error && errorId && <SourceFieldError id={errorId} message={error} />}
    </div>
  );
}
