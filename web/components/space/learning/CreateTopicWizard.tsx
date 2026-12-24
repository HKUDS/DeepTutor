"use client";

import { useMemo, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  Loader2,
  Sparkles,
  X,
} from "lucide-react";

import ModelSelector from "@/components/chat/home/ModelSelector";
import type { LLMSelection } from "@/features/chat/model/protocol";
import { useLLMOptions } from "@/hooks/useLLMOptions";
import { useModalDialog } from "@/hooks/useModalDialog";
import {
  catalogTranslate,
  hydrateTopicSource,
  toggleSourceSelection,
  useTopicSourceLibrary,
} from "@/hooks/useTopicSourceLibrary";
import {
  createMasteryTopic,
  type CreateTopicInput,
  type MasteryFolder,
  type MasteryTopic,
  type PriorLearningReference,
  type TopicSourceInput,
} from "@/lib/learning-api";

import { UNCATEGORIZED_FOLDER } from "@/lib/mastery-folders";

import { GoalStep, SourcesStep } from "./TopicWizardSteps";
import { PriorLearningSelection } from "./PriorLearningSelection";

/**
 * Creating a mastery goal: state the goal, choose the materials, done.
 *
 * The outline used to be the third step here — generated up front and edited
 * in a form before the learner had said a word to the tutor. That put the most
 * consequential decision of the whole course behind a static editor, at the
 * one moment the learner knows least about what the material actually holds.
 * Now creation stops at the materials, and the goal's first session designs
 * the outline in conversation, where "make this one harder" and "I already
 * know that chapter" are things you can simply say.
 *
 * So this dialog no longer names the goal either: a name is derived from the
 * goal server-side and stays renameable. Two boxes, not four.
 */
export function CreateTopicWizard({
  onClose,
  onCreated,
  returnFocusRef,
  folders = [],
  initialFolderId = UNCATEGORIZED_FOLDER,
}: {
  onClose: () => void;
  onCreated: (
    topic: MasteryTopic,
    selection: LLMSelection | null,
  ) => void;
  returnFocusRef: RefObject<HTMLElement | null>;
  /** Folders the new path can be filed in; none means no choice is offered. */
  folders?: MasteryFolder[];
  /** The folder the learner started from, preselected; "" is Uncategorized. */
  initialFolderId?: string;
}) {
  const { t } = useTranslation();
  const [folderId, setFolderId] = useState(() =>
    folders.some((folder) => folder.folder_id === initialFolderId)
      ? initialFolderId
      : UNCATEGORIZED_FOLDER,
  );
  const sourceTr = useMemo(() => catalogTranslate(t, false), [t]);
  const [step, setStep] = useState(1);
  const [goal, setGoal] = useState("");
  const [priorReferences, setPriorReferences] = useState<PriorLearningReference[]>([]);
  const [emoji, setEmoji] = useState("🧭");
  const {
    library,
    loading: libraryLoading,
    candidates,
    childLists,
    loadChildren,
  } = useTopicSourceLibrary(sourceTr);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [llm, setLlm] = useState<LLMSelection | null>(null);
  const {
    options,
    activeDefault,
    loading: llmLoading,
    error: llmError,
    refresh,
  } = useLLMOptions();
  const dialogRef = useModalDialog(onClose, busy, returnFocusRef);

  const toggleSource = (key: string) => {
    setSelected((previous) => toggleSourceSelection(previous, key, candidates));
  };

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const chosen = candidates.filter((candidate) =>
        selected.has(candidate.key),
      );
      const hydrated = await Promise.all(chosen.map(hydrateTopicSource));
      const sources: TopicSourceInput[] = [
        {
          kind: "goal",
          label: t("Learning goal"),
          excerpt: goal.trim(),
        },
        ...hydrated,
      ];
      const payload: CreateTopicInput = {
        goal: goal.trim(),
        emoji,
        sources,
        // No outline yet: the first session designs it with the tutor.
        modules: [],
        prior_learning_references: priorReferences,
        folder_id: folderId,
      };
      onCreated(await createMasteryTopic(payload), llm);
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Creation failed. Please retry."),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-[var(--overlay)] p-0 backdrop-blur-[2px] sm:items-center sm:p-6"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-topic-title"
        tabIndex={-1}
        className="flex max-h-[94dvh] w-full max-w-3xl flex-col overflow-hidden rounded-t-[26px] border border-[var(--border)] bg-[var(--card)] shadow-2xl outline-none sm:max-h-[88dvh] sm:rounded-xl"
      >
        <header className="flex items-start justify-between border-b border-[var(--border)] px-5 py-4 sm:px-7 sm:py-5">
          <div>
            <div className="flex items-center gap-2 text-xs font-medium text-[var(--primary)]">
              <Sparkles className="h-3.5 w-3.5" />
              {t("New mastery goal")}
            </div>
            <h2
              id="create-topic-title"
              className="mt-1 text-xl font-semibold tracking-tight text-[var(--foreground)]"
            >
              {step === 1 ? t("What do you want to master?") : t("Choose materials")}
            </h2>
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

        <div className="border-b border-[var(--border)] px-5 py-3 sm:px-7">
          <ol
            className="grid grid-cols-2 gap-2"
            aria-label={t("Creation steps")}
          >
            {[t("Goal"), t("Materials")].map((label, index) => {
              const number = index + 1;
              const active = number === step;
              const done = number < step;
              return (
                <li key={label} className="flex items-center gap-2">
                  <span
                    className={`flex h-6 w-6 items-center justify-center rounded-full text-[11px] font-semibold ${
                      active || done
                        ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                        : "bg-[var(--muted)] text-[var(--muted-foreground)]"
                    }`}
                  >
                    {done ? <Check className="h-3 w-3" /> : number}
                  </span>
                  <span
                    className={`hidden text-xs sm:inline ${
                      active
                        ? "font-medium text-[var(--foreground)]"
                        : "text-[var(--muted-foreground)]"
                    }`}
                  >
                    {label}
                  </span>
                </li>
              );
            })}
          </ol>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-6 sm:px-7">
          {step === 1 && (
            <GoalStep
              goal={goal}
              emoji={emoji}
              onGoal={(value) => {
                setGoal(value);
                setPriorReferences([]);
              }}
              onEmoji={setEmoji}
            />
          )}
          {step === 1 && folders.length > 0 && (
            <label className="mt-5 flex flex-col gap-1.5 text-xs font-medium text-[var(--muted-foreground)]">
              {t("Folder")}
              <select
                value={folderId}
                onChange={(event) => setFolderId(event.target.value)}
                className="h-9 w-full max-w-xs rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 text-[13px] font-normal text-[var(--foreground)] outline-none focus:border-[var(--ring)]"
              >
                <option value={UNCATEGORIZED_FOLDER}>{t("Uncategorized")}</option>
                {folders.map((folder) => (
                  <option key={folder.folder_id} value={folder.folder_id}>
                    {folder.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {step === 2 && (
            <SourcesStep
              library={library}
              loading={libraryLoading}
              selected={selected}
              onToggle={toggleSource}
              childLists={childLists}
              onExpand={loadChildren}
            />
          )}
          <div hidden={step !== 2}>
            <PriorLearningSelection goal={goal} selected={priorReferences} onChange={setPriorReferences} />
          </div>
          <fieldset disabled={busy} className="mt-5 border-0 p-0">
            <ModelSelector
              options={options}
              activeDefault={activeDefault}
              value={llm}
              loading={llmLoading}
              error={llmError}
              onChange={setLlm}
              onRefresh={() => void refresh({ force: true })}
              allowSystemDefault
              pinned
              placement="top"
            />
          </fieldset>
          {error && (
            <div className="mt-5 flex items-start gap-2 rounded-xl border border-red-500/20 bg-red-500/[0.06] p-3 text-xs leading-5 text-red-700 dark:text-red-300">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              {error}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-between border-t border-[var(--border)] px-5 py-4 sm:px-7">
          {step === 2 && (
            <button
              type="button"
              onClick={() => setStep(1)}
              disabled={busy}
              className="inline-flex h-10 items-center gap-2 rounded-xl px-3 text-sm text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
            >
              <ArrowLeft className="h-4 w-4" />
              {t("Back")}
            </button>
          )}
          {step === 1 ? (
            <button
              type="button"
              onClick={() => setStep(2)}
              disabled={!goal.trim()}
              className="ml-auto inline-flex h-10 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t("Choose sources")}
              <ArrowRight className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void create()}
              disabled={busy}
              className="ml-auto inline-flex h-10 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:opacity-50"
            >
              {busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Sparkles className="h-4 w-4" />
              )}
              {busy ? t("Creating…") : t("Design the outline with the tutor")}
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}
