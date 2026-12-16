"use client";

import { useMemo, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { AlertCircle, AlertTriangle, BookOpen, Loader2, X } from "lucide-react";

import { useModalDialog } from "@/hooks/useModalDialog";
import {
  catalogTranslate,
  hydrateTopicSource,
  toggleSourceSelection,
  useTopicSourceLibrary,
} from "@/hooks/useTopicSourceLibrary";
import {
  updateMasteryTopicSources,
  type MasteryTopic,
  type TopicSourceInput,
} from "@/lib/learning-api";
import {
  selectedKeysForTopicSources,
  topicSourceIdentity,
  unmatchedTopicSources,
} from "@/lib/topic-source-selection";

import { SourcesStep } from "./TopicWizardSteps";

/**
 * Edit the materials an existing mastery goal teaches from.
 *
 * Sources used to be write-once at creation. A goal created against a
 * conversation or a whole knowledge base could not be pointed at the part the
 * learner still needs, so the only options were to live with it or to rebuild
 * the goal — and lose its outline and mastery evidence. This dialog replaces
 * the list in place: the goal row stays server-owned, the modules and progress
 * are untouched, and a material the library no longer offers is named before
 * it is dropped.
 */
export function EditTopicMaterialsDialog({
  topic: initialTopic,
  onClose,
  onSaved,
  returnFocusRef,
}: {
  topic: MasteryTopic;
  onClose: () => void;
  onSaved: (topic: MasteryTopic) => void;
  returnFocusRef: RefObject<HTMLElement | null>;
}) {
  const [topic] = useState(initialTopic);
  const { t } = useTranslation();
  const sourceTr = useMemo(() => catalogTranslate(t, false), [t]);
  const { library, loading, candidates, childLists, loadChildren } =
    useTopicSourceLibrary(sourceTr);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialogRef = useModalDialog(onClose, busy, returnFocusRef);

  const attached = useMemo(
    () => topic.sources.filter((source) => source.kind !== "goal"),
    [topic.sources],
  );
  // Preselect every attached row the library still offers. Kept as a diff
  // against the automatic set rather than a snapshot, so a slow library slice
  // landing after the learner has already toggled something cannot lose the
  // rest of the preselection.
  const automatic = useMemo(
    () => selectedKeysForTopicSources(attached, candidates),
    [attached, candidates],
  );
  const [added, setAdded] = useState<Set<string>>(new Set());
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const selected = useMemo(() => {
    const next = new Set(automatic);
    for (const key of added) next.add(key);
    for (const key of removed) next.delete(key);
    return next;
  }, [automatic, added, removed]);

  const toggle = (key: string) => {
    const next = toggleSourceSelection(selected, key, candidates);
    setAdded(new Set([...next].filter((item) => !automatic.has(item))));
    setRemoved(new Set([...automatic].filter((item) => !next.has(item))));
  };

  const unmatched = useMemo(
    () => (loading ? [] : unmatchedTopicSources(attached, candidates)),
    [attached, candidates, loading],
  );

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const chosen = candidates.filter((candidate) =>
        selected.has(candidate.key),
      );
      const stored = new Map(
        attached.map((source) => [topicSourceIdentity(source), source]),
      );
      const sources: TopicSourceInput[] = await Promise.all(
        chosen.map(async (candidate) => {
          const input = await hydrateTopicSource(candidate);
          const match = stored.get(topicSourceIdentity(input));
          // Keep the stored row's id for materials that did not change, so a
          // later editor can still tell which row it is.
          return match ? { ...input, id: match.id } : input;
        }),
      );
      onSaved(await updateMasteryTopicSources(topic.path_id, sources, topic.path_revision));
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : t("Save failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-[var(--overlay)] p-0 backdrop-blur-[2px] sm:items-center sm:p-6">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="edit-materials-title"
        tabIndex={-1}
        className="flex max-h-[92dvh] w-full max-w-3xl flex-col overflow-hidden rounded-t-[26px] border border-[var(--border)] bg-[var(--card)] shadow-2xl outline-none sm:rounded-xl"
      >
        <header className="flex items-start justify-between border-b border-[var(--border)] px-5 py-4 sm:px-7">
          <div>
            <div className="flex items-center gap-2 text-[11px] font-medium text-[var(--primary)]">
              <BookOpen className="h-3.5 w-3.5" />
              {t("Materials")}
            </div>
            <h2
              id="edit-materials-title"
              className="mt-1 text-xl font-semibold tracking-tight"
            >
              {t("Edit materials")}
            </h2>
            <p className="mt-1.5 text-xs leading-5 text-[var(--muted-foreground)]">
              {t(
                "Changes apply from the next turn. Modules and progress are unchanged.",
              )}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label={t("Close")}
            className="rounded-lg p-2 text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-7">
          {unmatched.length > 0 && (
            <div className="mb-4 flex items-start gap-2.5 rounded-xl border border-amber-500/25 bg-amber-500/[0.07] p-3 text-xs leading-5 text-amber-800 dark:text-amber-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p>
                  {t(
                    "Some attached materials are no longer available and will be removed when you save:",
                  )}
                </p>
                <ul className="mt-1 list-disc pl-4">
                  {unmatched.map((source) => (
                    <li key={topicSourceIdentity(source)}>
                      {source.label || source.source_id || source.kind}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
          <SourcesStep
            library={library}
            loading={loading}
            selected={selected}
            onToggle={toggle}
            childLists={childLists}
            onExpand={loadChildren}
          />
          {error && (
            <div className="mt-4 flex items-start gap-2 rounded-xl border border-red-500/20 bg-red-500/[0.06] p-3 text-xs leading-5 text-red-700 dark:text-red-300">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              {error}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-[var(--border)] px-5 py-4 sm:px-7">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="inline-flex h-10 items-center rounded-xl px-3 text-sm text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
          >
            {t("Cancel")}
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={busy}
            className="inline-flex h-10 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {busy ? t("Saving...") : t("Save")}
          </button>
        </footer>
      </div>
    </div>
  );
}
