"use client";

import { useEffect, useState, type FormEvent, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, X } from "lucide-react";

import { useModalDialog } from "@/hooks/useModalDialog";
import {
  createMasteryFolder,
  fetchMasteryFolders,
  MasteryRequestError,
  setMasteryTopicFolders,
  renameMasteryFolder,
  type MasteryFolder,
  type MasteryTopic,
} from "@/lib/learning-api";
import { topicFolders } from "@/lib/mastery-folders";

import type { Translate } from "./format";

function saveError(
  reason: unknown,
  t: Translate,
  fallback: string,
): string {
  if (reason instanceof MasteryRequestError && reason.status === 409) {
    return t("A folder with this name already exists.");
  }
  return reason instanceof Error ? reason.message : t(fallback);
}

/** Creating a folder and renaming one are the same one-field form. */
export function FolderNameDialog({
  folder,
  onClose,
  onSaved,
  returnFocusRef,
}: {
  /** Present when renaming; absent when creating. */
  folder?: MasteryFolder;
  onClose: () => void;
  onSaved: (folder: MasteryFolder) => void;
  returnFocusRef: RefObject<HTMLElement | null>;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(folder?.name ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialogRef = useModalDialog(onClose, busy, returnFocusRef);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (busy || !trimmed) return;
    setBusy(true);
    setError("");
    try {
      onSaved(
        folder
          ? await renameMasteryFolder(folder.folder_id, trimmed)
          : await createMasteryFolder(trimmed),
      );
    } catch (reason) {
      setError(saveError(reason, t as Translate, "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-[var(--overlay)] p-5 backdrop-blur-[2px]">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="mastery-folder-dialog-title"
        tabIndex={-1}
        className="w-full max-w-sm rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-2xl outline-none"
      >
        <form onSubmit={(event) => void submit(event)}>
          <h2
            id="mastery-folder-dialog-title"
            className="text-base font-semibold"
          >
            {folder ? t("Rename folder") : t("New folder")}
          </h2>
          <input
            autoFocus
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={60}
            placeholder={t("Folder name")}
            aria-label={t("Folder name")}
            className="mt-4 h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 text-[13px] outline-none transition placeholder:text-[var(--muted-foreground)] focus:border-[var(--ring)]"
          />
          {error && (
            <p role="alert" className="mt-3 text-xs text-red-600">
              {error}
            </p>
          )}
          <div className="mt-5 flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              className="h-9 rounded-xl px-4 text-sm text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-50"
            >
              {t("Cancel")}
            </button>
            <button
              type="submit"
              disabled={busy || !name.trim()}
              className="inline-flex h-9 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:opacity-50"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {folder ? t("Save") : t("Create")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function TopicFolderPicker({
  folders,
  selected,
  onChange,
  disabled,
}: {
  folders: MasteryFolder[];
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  return (
    <fieldset className="mt-4 min-w-0" disabled={disabled}>
      <legend className="text-xs font-medium text-[var(--muted-foreground)]">
        {t("Folders")}
      </legend>
      <div className="mt-2 flex max-h-44 flex-col gap-0.5 overflow-y-auto">
        {folders.map(({ folder_id, name }) => (
          <label
            key={folder_id}
            className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-[var(--accent)]"
          >
            <input
              type="checkbox"
              className="accent-[var(--primary)]"
              checked={selected.includes(folder_id)}
              onChange={event => onChange(event.target.checked
                ? [...selected, folder_id]
                : selected.filter(id => id !== folder_id))}
            />
            <span className="truncate">{name}</span>
          </label>
        ))}
      </div>
      {!selected.length && (
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("Uncategorized")}</p>
      )}
    </fieldset>
  );
}

export function MoveToFolderDialog({
  topic,
  folders: knownFolders,
  onClose,
  onMoved,
  returnFocusRef,
}: {
  topic: MasteryTopic;
  /** The folders to offer; loaded here when the caller has none at hand. */
  folders?: MasteryFolder[];
  onClose: () => void;
  onMoved: (topic: MasteryTopic) => void;
  returnFocusRef: RefObject<HTMLElement | null>;
}) {
  const { t } = useTranslation();
  const current = topicFolders(topic).map(folder => folder.id);
  const [folders, setFolders] = useState<MasteryFolder[] | null>(
    knownFolders ?? null,
  );
  const [target, setTarget] = useState(current);
  const unchanged = current.length === target.length && current.every(id => target.includes(id));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialogRef = useModalDialog(onClose, busy, returnFocusRef);

  useEffect(() => {
    if (knownFolders) return;
    let cancelled = false;
    fetchMasteryFolders({ cache: "no-store" })
      .then((rows) => {
        if (!cancelled) setFolders(rows);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setFolders([]);
        setError(reason instanceof Error ? reason.message : t("Could not save."));
      });
    return () => {
      cancelled = true;
    };
  }, [knownFolders, t]);

  const move = async () => {
    if (busy || unchanged) return;
    setBusy(true);
    setError("");
    try {
      onMoved(await setMasteryTopicFolders(topic.path_id, target));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-[var(--overlay)] p-5 backdrop-blur-[2px]">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="mastery-move-dialog-title"
        tabIndex={-1}
        className="w-full max-w-sm rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-2xl outline-none"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id="mastery-move-dialog-title" className="text-base font-semibold">
            {t("Edit folders for {{name}}", { name: topic.name })}
          </h2>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label={t("Close")}
            className="rounded-lg p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        {folders === null ? (
          <div className="flex justify-center py-6 text-[var(--muted-foreground)]">
            <Loader2 className="h-4 w-4 animate-spin" />
          </div>
        ) : (
          <TopicFolderPicker folders={folders} selected={target} onChange={setTarget} disabled={busy} />
        )}
        {error && (
          <p role="alert" className="mt-3 text-xs text-red-600">
            {error}
          </p>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="h-9 rounded-xl px-4 text-sm text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-50"
          >
            {t("Cancel")}
          </button>
          <button
            type="button"
            onClick={() => void move()}
            disabled={busy || unchanged}
            className="inline-flex h-9 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:opacity-50"
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {t("Save")}
          </button>
        </div>
      </div>
    </div>
  );
}
