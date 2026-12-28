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
  BookMarked,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  addZoteroSource,
  getZoteroConfig,
  listZoteroCollections,
  listZoteroSources,
  removeZoteroSource,
  updateZoteroConfig,
  type ZoteroCollection,
  type ZoteroConfig,
  type ZoteroSource,
} from "@/features/knowledge/api/sources";
import { OutcomeUnknownError } from "@/features/knowledge/model/outcome";
import type { SourceChange } from "@/features/knowledge/model/source-change";
import { formatKnowledgeTimestamp } from "@/lib/knowledge-helpers";
import { isZoteroLibraryId } from "@/lib/source-input";

import { SourceChangeNotices, useSourceChanges } from "./SourceChanges";
import {
  RemoveSourceDialog,
  SourceError,
  SourceFieldError,
} from "./SourceFeedback";
import {
  SourceSyncSummary,
  useSourceSync,
  type SourceSyncProps,
} from "./SourceSync";

const sourceName = (
  source: Pick<
    ZoteroSource,
    "library_type" | "library_id" | "collection_key" | "collection_name"
  >,
) =>
  [
    `${source.library_type}/${source.library_id}`,
    source.collection_name || source.collection_key,
  ]
    .filter(Boolean)
    .join(" · ");

export default function KbZoteroSourcesSection(props: SourceSyncProps) {
  const { kbName } = props;
  const { t } = useTranslation();
  const [sources, setSources] = useState<ZoteroSource[]>([]);
  const [config, setConfig] = useState<ZoteroConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [showConfigForm, setShowConfigForm] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Account settings form
  const [userIdInput, setUserIdInput] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [savingConfig, setSavingConfig] = useState(false);

  // Add source form
  const [libraryType, setLibraryType] = useState<"user" | "group">("user");
  const [libraryIdInput, setLibraryIdInput] = useState("");
  const [collectionKeyInput, setCollectionKeyInput] = useState("");
  const [collectionNameInput, setCollectionNameInput] = useState("");
  const [collections, setCollections] = useState<ZoteroCollection[]>([]);
  const [loadingCollections, setLoadingCollections] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [libraryIdInvalid, setLibraryIdInvalid] = useState(false);
  const libraryIdRef = useRef<HTMLInputElement>(null);

  const [removing, setRemoving] = useState<ZoteroSource | null>(null);

  const readSources = useCallback(async () => {
    const list = await listZoteroSources(kbName);
    setSources(list);
    return list;
  }, [kbName]);

  /** Resolves to null when the list or the account settings could not be read. */
  const refresh = useCallback(async () => {
    try {
      const [list, cfg] = await Promise.all([readSources(), getZoteroConfig()]);
      setConfig(cfg);
      setUserIdInput(cfg.user_id || "");
      return list;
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

  const handleSaveConfig = async () => {
    setSavingConfig(true);
    setError(null);
    try {
      const payload: { user_id?: string; api_key?: string } = {
        user_id: userIdInput.trim(),
      };
      if (apiKeyInput.trim()) {
        payload.api_key = apiKeyInput.trim();
      }
      const updated = await updateZoteroConfig(payload);
      setConfig(updated);
      setApiKeyInput("");
      setShowConfigForm(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingConfig(false);
    }
  };

  const changes = useSourceChanges(readSources);
  const { syncing, blocked, handleSync, checkChange, snapshot } = useSourceSync(
    "zotero",
    props,
    sources,
    refresh,
    setError,
    changes,
  );

  const resetForm = () => {
    setLibraryType("user");
    setLibraryIdInput("");
    setCollectionKeyInput("");
    setCollectionNameInput("");
    setCollections([]);
    setShowAddForm(false);
  };

  const clearFormErrors = () => {
    setFormError(null);
    setLibraryIdInvalid(false);
  };

  /** An empty ID is left to the server, which may have a default User ID. */
  const checkLibraryId = () => {
    clearFormErrors();
    const id = libraryIdInput.trim();
    if (!id || isZoteroLibraryId(id)) return true;
    setLibraryIdInvalid(true);
    libraryIdRef.current?.focus();
    return false;
  };

  const handleLoadCollections = async () => {
    if (!checkLibraryId()) return;
    setLoadingCollections(true);
    try {
      const items = await listZoteroCollections(
        libraryType,
        libraryIdInput.trim(),
      );
      setCollections(items);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingCollections(false);
    }
  };

  const canAdd =
    !!libraryIdInput.trim() || (libraryType === "user" && !!config?.user_id);

  const handleAdd = async (event: FormEvent) => {
    event.preventDefault();
    if (!canAdd || blocked || submitting || !checkLibraryId()) return;
    const payload = {
      library_type: libraryType,
      library_id: libraryIdInput.trim(),
      collection_key: collectionKeyInput.trim(),
      collection_name: collectionNameInput.trim(),
    };
    // The server fills in the saved User ID when the field is empty.
    const libraryId = payload.library_id || config?.user_id.trim() || "";
    const change: SourceChange<ZoteroSource> = {
      action: "add",
      name: sourceName({ ...payload, library_id: libraryId }),
      isSame: (source) =>
        source.library_type === payload.library_type &&
        source.library_id === libraryId &&
        source.collection_key === payload.collection_key,
      hasSettings: () => true,
    };
    setSubmitting(true);
    setError(null);
    changes.dismiss(change.name);
    try {
      await addZoteroSource(kbName, payload);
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
            {t("Zotero Sources")}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--muted-foreground)]">
            {t(
              "Sync PDF attachments from a Zotero user or group library into this knowledge base.",
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowConfigForm((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
          >
            <KeyRound className="h-3 w-3" />
            {config?.configured
              ? t("Zotero settings")
              : t("Configure Zotero")}
          </button>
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
              setShowAddForm((v) => !v);
            }}
            className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            <Plus className="h-3 w-3" />
            {t("Add source")}
          </button>
        </div>
      </div>

      {/* Account credentials status & editor */}
      {showConfigForm && (
        <div className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
          <div className="text-[12px] font-medium text-[var(--foreground)]">
            {t("Zotero account credentials")}
          </div>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {t(
              "Saved globally in runtime settings and shared by Zotero sync and the Zotero search tool.",
            )}
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField label={t("Default Zotero User ID")}>
              <input
                type="text"
                value={userIdInput}
                onChange={(e) => setUserIdInput(e.target.value)}
                placeholder="12345678"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
            <FormField
              label={t("Zotero API Key")}
              help={
                config?.api_key_set
                  ? t("API key is saved. Leave blank to keep the existing key.")
                  : t("Required for private user libraries and group libraries.")
              }
            >
              <input
                type="password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder={config?.api_key_set ? "••••••••" : ""}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleSaveConfig()}
              disabled={savingConfig}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {savingConfig && <Loader2 className="h-3 w-3 animate-spin" />}
              {t("Save")}
            </button>
            <button
              type="button"
              onClick={() => {
                setError(null);
                setShowConfigForm(false);
              }}
              className="rounded-md px-3 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
            >
              {t("Cancel")}
            </button>
          </div>
        </div>
      )}

      <SourceSyncSummary snapshot={snapshot} />

      {error && <SourceError message={error} />}

      <SourceChangeNotices
        notices={changes.notices}
        onCheck={(change) => void checkChange(change)}
        onDismiss={changes.dismiss}
      />

      {/* Add source form */}
      {showAddForm && (
        <form
          noValidate
          onSubmit={(event) => void handleAdd(event)}
          className="space-y-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3"
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField label={t("Library type")}>
              <select
                value={libraryType}
                onChange={(e) => {
                  setLibraryType(e.target.value as "user" | "group");
                  setCollections([]);
                  clearFormErrors();
                }}
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              >
                <option value="user">{t("User library")}</option>
                <option value="group">{t("Group library")}</option>
              </select>
            </FormField>
            <FormField
              label={t("Library ID")}
              errorId="zotero-source-library-error"
              error={
                libraryIdInvalid
                  ? t(
                      "The Library ID can only contain digits. A username or group name does not work here.",
                    )
                  : undefined
              }
              help={
                libraryType === "user" && config?.user_id
                  ? t("Leave empty to use default User ID ({{id}}).", {
                      id: config.user_id,
                    })
                  : t("Numeric Zotero User ID or Group ID")
              }
            >
              <input
                ref={libraryIdRef}
                type="text"
                inputMode="numeric"
                value={libraryIdInput}
                onChange={(e) => {
                  setLibraryIdInput(e.target.value);
                  clearFormErrors();
                }}
                aria-invalid={libraryIdInvalid || undefined}
                aria-describedby={
                  libraryIdInvalid ? "zotero-source-library-error" : undefined
                }
                placeholder={
                  libraryType === "user" && config?.user_id
                    ? config.user_id
                    : "12345678"
                }
                className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
              />
            </FormField>
            <FormField
              label={t("Collection (optional)")}
              help={t("Leave empty to sync all PDFs in the library.")}
            >
              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={collectionKeyInput}
                    onChange={(e) => {
                      setCollectionKeyInput(e.target.value);
                      setCollectionNameInput("");
                      setFormError(null);
                    }}
                    placeholder="ABCD1234"
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12.5px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
                  />
                  <button
                    type="button"
                    onClick={() => void handleLoadCollections()}
                    disabled={loadingCollections}
                    className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[11.5px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] disabled:opacity-50"
                  >
                    {loadingCollections ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      t("Load collections")
                    )}
                  </button>
                </div>
                {collections.length > 0 && (
                  <select
                    value={collectionKeyInput}
                    onChange={(e) => {
                      const key = e.target.value;
                      setCollectionKeyInput(key);
                      const found = collections.find((c) => c.key === key);
                      setCollectionNameInput(found?.name ?? "");
                    }}
                    className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-[12px] text-[var(--foreground)] outline-none focus:border-[var(--primary)]"
                  >
                    <option value="">{t("Entire library (all PDFs)")}</option>
                    {collections.map((col) => (
                      <option key={col.key} value={col.key}>
                        {col.name} ({col.key})
                      </option>
                    ))}
                  </select>
                )}
              </div>
            </FormField>
          </div>
          {formError && <SourceError message={formError} />}
          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={blocked || submitting || !canAdd}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {submitting && <Loader2 className="h-3 w-3 animate-spin" />}
              {t("Add")}
            </button>
            <button
              type="button"
              onClick={() => {
                clearFormErrors();
                setShowAddForm(false);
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
          <BookMarked className="mx-auto mb-2 h-6 w-6 text-[var(--muted-foreground)]" />
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {t(
              'No Zotero sources yet. Configure your credentials and click "Add source" to sync PDFs.',
            )}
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
            await removeZoteroSource(kbName, removing.id);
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
      <label className="block space-y-1">
        <span className="block text-[11.5px] font-medium text-[var(--foreground)]">
          {label}
        </span>
        {children}
        {help && (
          <span className="block text-[10.5px] text-[var(--muted-foreground)]">
            {help}
          </span>
        )}
      </label>
      {error && errorId && <SourceFieldError id={errorId} message={error} />}
    </div>
  );
}

function SourceCard({
  source,
  busy,
  onRemove,
}: {
  source: ZoteroSource;
  busy: boolean;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const statusColor =
    source.last_sync_status === "success"
      ? "bg-emerald-500"
      : source.last_sync_status === "error"
        ? "bg-red-500"
        : "bg-[var(--muted-foreground)]/50";
  const syncedAt = source.last_synced_at
    ? formatKnowledgeTimestamp(source.last_synced_at)
    : null;

  return (
    <div className="flex items-start justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--background)] p-3">
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex items-center gap-2">
          <span
            className={`inline-block h-2 w-2 shrink-0 rounded-full ${statusColor}`}
          />
          <span className="truncate font-mono text-[12.5px] font-medium text-[var(--foreground)]">
            {source.library_type}/{source.library_id}
          </span>
          {(source.collection_name || source.collection_key) && (
            <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 text-[10.5px] text-[var(--muted-foreground)]">
              {source.collection_name || source.collection_key}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-[var(--muted-foreground)]">
          {source.last_synced_version > 0 && (
            <span>
              v{source.last_synced_version}
            </span>
          )}
          <span>
            {t("PDFs")}: {source.files_synced}
          </span>
          {syncedAt && (
            <span>
              {t("Synced")} {syncedAt}
            </span>
          )}
        </div>
        {source.last_sync_error && (
          <div className="text-[11px] text-red-600 dark:text-red-400">
            {source.last_sync_error}
          </div>
        )}
        {!source.last_sync_error && source.last_sync_warning && (
          <div className="text-[11px] text-amber-600 dark:text-amber-400">
            {source.last_sync_warning}
          </div>
        )}
      </div>
      <Tooltip label={t("Remove")} side="left">
        <button
          type="button"
          onClick={onRemove}
          disabled={busy}
          aria-label={t("Remove source")}
          className="rounded-md p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-red-500/10 hover:text-red-600 disabled:opacity-40"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </Tooltip>
    </div>
  );
}
