"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import type { Block, QuizAttempt } from "@/lib/book-types";
import {
  isChoiceQuizQuestion,
  isMultipleSelectQuizQuestion,
  normalizeQuizQuestionType,
  parseOptionKeys,
  resolveChoiceAnswerKey,
} from "@/lib/quiz-question-type";

export interface QuizAttemptArgs {
  questionId?: string;
  userAnswer?: string;
  /** `undefined` when the reader revealed a written answer without self-grading. */
  isCorrect?: boolean;
}

interface QuizQuestion {
  question_id?: string;
  question?: string;
  question_type?: string;
  options?: Record<string, string> | null;
  correct_answer?: string;
  explanation?: string;
  difficulty?: string;
}

export interface QuizBlockProps {
  block: Block;
  onAttempt?: (block: Block, args: QuizAttemptArgs) => void;
  /** Previous attempts, so answering survives a page switch or a refresh. */
  attempts?: QuizAttempt[];
  onRequestSupplement?: () => void;
  supplementing?: boolean;
}

export default function QuizBlock({
  block,
  onAttempt,
  attempts,
  onRequestSupplement,
  supplementing = false,
}: QuizBlockProps) {
  const { t } = useTranslation();
  const questions =
    (block.payload?.questions as QuizQuestion[] | undefined) || [];

  // Latest attempt per question — what the reader last did here.
  const lastAttempts = useMemo(() => {
    const byQuestion = new Map<string, QuizAttempt>();
    for (const attempt of attempts ?? []) {
      if (attempt.block_id !== block.id) continue;
      byQuestion.set(attempt.question_id, attempt);
    }
    return byQuestion;
  }, [attempts, block.id]);

  const [gotSomethingWrong, setGotSomethingWrong] = useState(false);
  const hasRecordedMiss = useMemo(
    () => [...lastAttempts.values()].some((a) => a.is_correct === false),
    [lastAttempts],
  );
  const offerSupplement =
    !!onRequestSupplement && (gotSomethingWrong || hasRecordedMiss);

  if (questions.length === 0) {
    return (
      <div className="text-sm text-[var(--muted-foreground)]">
        {t("No quiz questions generated.")}
      </div>
    );
  }

  return (
    <section>
      <div className="mb-3 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--primary)]">
        <span className="h-px flex-1 bg-[var(--primary)]/20" />
        {t("Quick Check")}
        <span className="h-px flex-1 bg-[var(--primary)]/20" />
      </div>
      <div className="space-y-3">
        {questions.map((q, idx) => (
          <QuizQuestionCard
            key={q.question_id || `${block.id}:${idx + 1}`}
            index={idx}
            question={q}
            questionId={q.question_id || `${block.id}:${idx + 1}`}
            previous={lastAttempts.get(
              q.question_id || `${block.id}:${idx + 1}`,
            )}
            onAttempt={(args) => {
              if (args.isCorrect === false) setGotSomethingWrong(true);
              onAttempt?.(block, args);
            }}
          />
        ))}
      </div>

      {offerSupplement && (
        <div className="mt-3 flex items-center justify-between gap-3 rounded-xl border border-dashed border-[var(--primary)]/40 bg-[var(--primary)]/[0.04] px-3 py-2">
          <span className="text-xs text-[var(--muted-foreground)]">
            {t("Missed one? I can add a worked explanation and an easier set.")}
          </span>
          <button
            type="button"
            onClick={onRequestSupplement}
            disabled={supplementing}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-[rgb(var(--dt-ink,55_53_47)/0.05)] px-2.5 py-1 transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.085)] text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--primary)] disabled:cursor-not-allowed disabled:opacity-60"
          >
            {supplementing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {supplementing ? t("Adding…") : t("Add extra practice")}
          </button>
        </div>
      )}
    </section>
  );
}

function QuizQuestionCard({
  index,
  question,
  questionId,
  previous,
  onAttempt,
}: {
  index: number;
  question: QuizQuestion;
  questionId: string;
  previous?: QuizAttempt;
  onAttempt?: (args: QuizAttemptArgs) => void;
}) {
  const { t } = useTranslation();
  const normalizedType = normalizeQuizQuestionType(question.question_type);
  const options = question.options || {};
  const isChoice = isChoiceQuizQuestion(normalizedType);
  const isMultipleSelect = isMultipleSelectQuizQuestion(normalizedType);
  const hasOptions = isChoice || isMultipleSelect;
  const correct = String(question.correct_answer || "").trim();
  const correctChoiceKey = resolveChoiceAnswerKey(correct, options);
  const correctKeys = isMultipleSelect ? parseOptionKeys(correct) : [];

  // Restore what the reader last did, so leaving and coming back doesn't wipe
  // their answers — the attempts were always persisted, just never read back.
  // Multiple-select selections ride in the same string slot as the canonical
  // comma-joined key set (``"A,C"``), matching ``correct_answer``.
  const initialSelected =
    previous && hasOptions
      ? isMultipleSelect
        ? parseOptionKeys(previous.user_answer || "").join(",") || null
        : previous.user_answer || null
      : null;
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const [revealed, setRevealed] = useState(!!previous);
  // The selection as it stood when the answer was revealed. Grading reads
  // only this snapshot: picking options after revealing (e.g. reveal with
  // nothing selected, then tap A, then C) must not record an attempt for a
  // selection the reader made while looking at the answer.
  const [revealedSelection, setRevealedSelection] = useState<string | null>(
    previous ? initialSelected : null,
  );
  const [selfGraded, setSelfGraded] = useState<boolean | null>(
    previous && !hasOptions ? previous.is_correct : null,
  );

  // One graded attempt per reveal: changing the selection while the answer
  // is showing must not silently record another attempt. Hiding the answer
  // and revealing again is the explicit retry that records a new one. A
  // restored previous attempt starts out already reported.
  const reportedRef = useRef<boolean>(!!previous);

  // Option questions grade themselves the moment the answer is revealed;
  // multiple-select by exact set match, with no partial credit.
  useEffect(() => {
    if (!revealed) {
      reportedRef.current = false;
      return;
    }
    if (!hasOptions || !revealedSelection || !onAttempt) return;
    if (reportedRef.current) return;
    reportedRef.current = true;
    onAttempt({
      questionId,
      userAnswer: revealedSelection,
      isCorrect: isMultipleSelect
        ? correctKeys.length > 0
          ? parseOptionKeys(revealedSelection).join(",") ===
            correctKeys.join(",")
          : undefined
        : correctChoiceKey
          ? revealedSelection.toUpperCase() === correctChoiceKey
          : undefined,
    });
  }, [
    hasOptions,
    isMultipleSelect,
    revealed,
    revealedSelection,
    onAttempt,
    questionId,
    correctChoiceKey,
    correctKeys,
    index,
  ]);

  const toggleOption = (upperKey: string) => {
    if (!isMultipleSelect) {
      setSelected(upperKey);
      return;
    }
    setSelected((current) => {
      const keys = parseOptionKeys(current || "");
      const next = keys.includes(upperKey)
        ? keys.filter((key) => key !== upperKey)
        : parseOptionKeys([...keys, upperKey].join(","));
      return next.join(",") || null;
    });
  };

  const recordSelfGrade = (isCorrect: boolean) => {
    setSelfGraded(isCorrect);
    onAttempt?.({
      questionId,
      userAnswer: isCorrect ? "self:correct" : "self:incorrect",
      isCorrect,
    });
  };

  return (
    <div className="rounded-xl bg-[rgb(var(--dt-ink,55_53_47)/0.03)] p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-start gap-2">
          <span className="pt-0.5 text-sm font-medium text-[var(--foreground)]">
            {index + 1}.
          </span>
          <div className="min-w-0 flex-1">
            <MarkdownRenderer
              content={String(question.question || t("(missing)"))}
              variant="compact"
              className="font-sans text-sm font-medium text-[var(--foreground)] [&_ol]:my-2 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-1.5 [&_pre]:my-2 [&_ul]:my-2"
              enableMath
            />
          </div>
        </div>
        {question.difficulty && (
          <span className="rounded-full bg-[var(--muted)] px-2 py-0.5 text-[10px] uppercase tracking-wider text-[var(--muted-foreground)]">
            {question.difficulty}
          </span>
        )}
      </div>

      {hasOptions && Object.keys(options).length > 0 ? (
        <div className="mt-3 space-y-1.5">
          {isMultipleSelect && (
            <div className="text-xs text-[var(--muted-foreground)]">
              {t("Select all that apply.")}
            </div>
          )}
          {Object.entries(options).map(([key, label]) => {
            const upperKey = key.toUpperCase();
            const isSelected = isMultipleSelect
              ? parseOptionKeys(selected || "").includes(upperKey)
              : selected === upperKey;
            const isCorrect =
              revealed &&
              (isMultipleSelect
                ? correctKeys.includes(upperKey)
                : upperKey === correctChoiceKey);
            const isWrongPick =
              revealed &&
              isSelected &&
              (isMultipleSelect
                ? correctKeys.length > 0 && !correctKeys.includes(upperKey)
                : !!correctChoiceKey && upperKey !== correctChoiceKey);
            return (
              <button
                key={key}
                aria-pressed={isMultipleSelect ? isSelected : undefined}
                onClick={() => toggleOption(upperKey)}
                className={`flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left text-sm transition-colors ${
                  isCorrect
                    ? "border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-100"
                    : isWrongPick
                      ? "border-rose-300 bg-rose-50 text-rose-900 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-100"
                      : isSelected
                        ? "border-[var(--primary)] bg-[var(--primary)]/8 text-[var(--foreground)]"
                        : "border-transparent bg-[rgb(var(--dt-ink,55_53_47)/0.035)] text-[var(--foreground)] hover:bg-[rgb(var(--dt-ink,55_53_47)/0.06)]"
                }`}
              >
                <span className="font-mono text-xs uppercase text-[var(--muted-foreground)]">
                  {upperKey}.
                </span>
                <div className="min-w-0 flex-1 break-words">
                  <MarkdownRenderer
                    content={label}
                    variant="compact"
                    className="font-sans text-sm [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-0"
                    enableMath
                  />
                </div>
                {isCorrect && <CheckCircle2 className="mt-0.5 h-4 w-4" />}
                {isWrongPick && <XCircle className="mt-0.5 h-4 w-4" />}
              </button>
            );
          })}
        </div>
      ) : (
        <div className="mt-2 text-xs text-[var(--muted-foreground)]">
          {normalizedType === "written"
            ? t("Think about your answer, then reveal the solution.")
            : t("Open response — click reveal to see the model answer.")}
        </div>
      )}

      <div className="mt-3 flex items-center justify-between gap-2">
        <button
          onClick={() => {
            if (!revealed) setRevealedSelection(selected);
            setRevealed((v) => !v);
          }}
          className="inline-flex items-center gap-1.5 rounded-md bg-[rgb(var(--dt-ink,55_53_47)/0.05)] px-2.5 py-1 transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.085)] text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--primary)]"
        >
          {revealed ? (
            <EyeOff className="h-3.5 w-3.5" />
          ) : (
            <Eye className="h-3.5 w-3.5" />
          )}
          {revealed ? t("Hide answer") : t("Reveal answer")}
        </button>
        {revealed && correct && hasOptions && (
          <span className="text-xs text-[var(--muted-foreground)]">
            {t("Answer")}:{" "}
            <span className="font-mono text-[var(--foreground)]">
              {isMultipleSelect
                ? correctKeys.join(",") || correct
                : correctChoiceKey || correct}
            </span>
          </span>
        )}
      </div>

      {revealed && correct && !hasOptions && (
        <div className="mt-2 rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.035)] p-2">
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--muted-foreground)]">
            {t("Answer")}
          </div>
          <MarkdownRenderer
            content={correct}
            variant="compact"
            className="font-sans text-sm text-[var(--foreground)] [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-1.5 [&_pre]:my-2"
            enableMath
          />
        </div>
      )}

      {/* Written answers can only be graded by the reader. Without this they
          were invisible to progress entirely — practice chapters scored zero. */}
      {revealed && !hasOptions && (
        <div className="mt-2 flex items-center justify-between gap-2 rounded-lg bg-[var(--muted)]/30 px-2.5 py-1.5">
          <span className="text-xs text-[var(--muted-foreground)]">
            {t("How did you do?")}
          </span>
          <div className="flex items-center gap-1.5">
            <SelfGradeButton
              active={selfGraded === true}
              tone="correct"
              label={t("Got it right")}
              onClick={() => recordSelfGrade(true)}
            />
            <SelfGradeButton
              active={selfGraded === false}
              tone="incorrect"
              label={t("Missed it")}
              onClick={() => recordSelfGrade(false)}
            />
          </div>
        </div>
      )}

      {revealed && question.explanation && (
        <div className="mt-2 rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.045)] p-2">
          <MarkdownRenderer
            content={String(question.explanation)}
            variant="compact"
            enableMath
          />
        </div>
      )}
    </div>
  );
}

function SelfGradeButton({
  active,
  tone,
  label,
  onClick,
}: {
  active: boolean;
  tone: "correct" | "incorrect";
  label: string;
  onClick: () => void;
}) {
  const activeClass =
    tone === "correct"
      ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-200"
      : "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-200";
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors ${
        active
          ? activeClass
          : "border-transparent bg-[rgb(var(--dt-ink,55_53_47)/0.05)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      }`}
    >
      {tone === "correct" ? (
        <CheckCircle2 className="h-3 w-3" />
      ) : (
        <XCircle className="h-3 w-3" />
      )}
      {label}
    </button>
  );
}
