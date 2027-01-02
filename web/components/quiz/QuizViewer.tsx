"use client";

import {
  type ChangeEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Eye,
  ImagePlus,
  Loader2,
  MessageSquarePlus,
  RotateCcw,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import {
  useAllFollowupThreads,
  useQuizFollowupController,
} from "@/context/QuizFollowupContext";
import {
  isChoiceQuizQuestion,
  isConceptQuizQuestion,
  isFillInBlankQuizQuestion,
  isMultipleSelectQuizQuestion,
  normalizeQuizQuestionType,
  parseOptionKeys,
  resolveChoiceAnswerKey,
  resolveConceptAnswer,
} from "@/lib/quiz-question-type";
import {
  readFileAsBase64,
  startQuizJudge,
  type QuizJudgeHandle,
} from "@/lib/quiz-judge";
import { numericEquivalent, sameAnswerText } from "@/lib/numeric-answer";
import { QUIZ_TYPE_LABEL_KEYS, type QuizQuestion } from "@/lib/quiz-types";
import {
  parseQuizVerdict,
  resolveQuizAssessment,
  type QuizVerdict,
} from "@/lib/quiz-verdict";
import QuizVerdictSummary from "@/components/quiz/QuizVerdictSummary";
import CategoryMenu from "@/components/space/question-bank/CategoryMenu";
import {
  addEntryToCategory,
  createCategory,
  listCategories,
  lookupNotebookEntry,
  updateNotebookEntry,
  upsertNotebookEntry,
  type NotebookCategory,
} from "@/lib/notebook-api";
import { recordQuizResults } from "@/lib/session-api";
import { apiUrl } from "@/lib/api";
import Tooltip from "@/shared/ui/Tooltip";
import { normalizeLanguage } from "@/i18n/languages";

import { randomUuid } from "@/lib/random-uuid";

/** Resolve a possibly-relative AttachmentStore URL to an absolute one so
 *  ``<img src>`` works regardless of the API/frontend port pairing. */
function resolveImageSrc(url: string | null | undefined): string | undefined {
  if (!url) return undefined;
  if (/^(https?:|data:|blob:)/i.test(url)) return url;
  return apiUrl(url);
}

interface QuizViewerProps {
  questions: QuizQuestion[];
  sessionId?: string | null;
  /**
   * The ``turn_id`` of the assistant turn that produced this quiz. Scopes
   * notebook lookups/upserts so two quizzes generated in the same chat
   * session don't share answer state — positional question ids
   * (``q_1``..``q_N``) repeat across quizzes (issues #487 / #677). When
   * absent (only legacy turns persisted before turn ids existed), the card
   * is local-only: answers grade client-side but the notebook is never
   * read or written, so state can't leak across quizzes.
   */
  turnId?: string | null;
  language?: string;
}

type AnswerImage = {
  /**
   * Local-only identifier used to key React lists and to remove a
   * specific image. When the image has been persisted server-side the
   * field is replaced with the stable AttachmentStore id.
   */
  id: string;
  /** Base64 (no ``data:`` prefix) when freshly picked client-side. */
  base64: string | null;
  /** AttachmentStore URL once the upsert response confirms persistence. */
  url: string | null;
  filename: string;
  mime: string;
  /** Blob: URL for the local <img> preview when ``base64`` is present. */
  previewUrl: string | null;
};

type AnswerState = {
  selected: string | null;
  typed: string;
  submitted: boolean;
  images: AnswerImage[];
  restoredVerdict?: QuizVerdict | null;
  quizAttemptId?: string;
  submissionId?: string;
};

const EMPTY_ANSWER: AnswerState = {
  selected: null,
  typed: "",
  submitted: false,
  images: [],
};

function makeAnswerImageId(): string {
  return randomUuid().replaceAll("-", "").slice(0, 12);
}

type JudgmentState = {
  text: string;
  isStreaming: boolean;
  error: string | null;
  verdict?: QuizVerdict | null;
};

/** i18n keys for the difficulty badge; unknown values are shown as-is. */
const DIFFICULTY_LABEL_KEYS: Record<string, string> = {
  easy: "Easy",
  medium: "Medium",
  hard: "Hard",
};

const EMPTY_JUDGMENT: JudgmentState = {
  text: "",
  isStreaming: false,
  error: null,
  verdict: null,
};

type AnswerView = "reference" | "judgment";

function getQuestionKey(question: QuizQuestion, index: number): string {
  return question.question_id || `question_${index + 1}`;
}

function isMultipleChoice(question: QuizQuestion): boolean {
  return (
    isChoiceQuizQuestion(question.question_type) &&
    !!question.options &&
    Object.keys(question.options).length > 0
  );
}

function isMultipleSelect(question: QuizQuestion): boolean {
  return (
    isMultipleSelectQuizQuestion(question.question_type) &&
    !!question.options &&
    Object.keys(question.options).length > 0
  );
}

/**
 * Auto-gradable question types: choice, concept (T/F), fill_in_blank.
 * Open-ended types (short_answer, written, coding) are excluded — their
 * answers are graded by the learner against the reference, not by exact
 * string match.
 */
function isAutoGradable(question: QuizQuestion): boolean {
  return (
    isMultipleChoice(question) ||
    isMultipleSelect(question) ||
    isConceptQuizQuestion(question.question_type) ||
    isFillInBlankQuizQuestion(question.question_type)
  );
}

function getUserAnswer(question: QuizQuestion, answer: AnswerState): string {
  // Choice + concept use the ``selected`` field (option key / "true" / "false").
  if (
    isMultipleChoice(question) ||
    isMultipleSelect(question) ||
    isConceptQuizQuestion(question.question_type)
  ) {
    return answer.selected ?? "";
  }
  // Fill-in-blank + free-text types use the typed string.
  return answer.typed.trim();
}

function resolveObjectiveChoiceKey(question: QuizQuestion): string {
  return resolveChoiceAnswerKey(question.correct_answer, question.options);
}

/** Null means the numeric labels could not be paired. */
function matchAnswer(question: QuizQuestion, answer: AnswerState): boolean | null {
  const userAnswer = getUserAnswer(question, answer);
  if (!userAnswer) return false;
  const correct = question.correct_answer.trim();
  if (isMultipleSelect(question)) {
    // Exact set match: A+C and C+A are correct; A alone or A+B+C are not.
    const expected = parseOptionKeys(correct);
    const actual = parseOptionKeys(userAnswer);
    return (
      expected.length > 0 &&
      expected.length === actual.length &&
      expected.every((key) => actual.includes(key))
    );
  }
  if (isMultipleChoice(question)) {
    return userAnswer.toUpperCase() === resolveObjectiveChoiceKey(question);
  }
  if (isConceptQuizQuestion(question.question_type)) {
    const correctTF = resolveConceptAnswer(correct);
    return userAnswer.toLowerCase() === correctTF;
  }
  // Numeric keys also accept other notations ("1.250,50" for "1250.50").
  if (sameAnswerText(userAnswer, correct)) return true;
  const numeric = numericEquivalent(userAnswer, correct);
  return numeric.unresolvedLabels ? null : numeric.correct;
}

/**
 * Choice / true-false items graded by exact match. A key that names no
 * option or no truth value ("Richtig, weil …", or no key at all) leaves the
 * item to the AI judge instead.
 */
function hasObjectiveKey(question: QuizQuestion): boolean {
  const key = question.correct_answer.trim();
  if (!key) return false;
  if (isMultipleSelect(question)) {
    const keys = parseOptionKeys(key);
    return (
      keys.length >= 2 &&
      keys.every((k) => k in (question.options ?? {}))
    );
  }
  if (isMultipleChoice(question)) {
    return resolveObjectiveChoiceKey(question) !== "";
  }
  if (isConceptQuizQuestion(question.question_type)) {
    return resolveConceptAnswer(key) !== "";
  }
  return false;
}

/** Exact matching first; the AI verdict only grades what it cannot. */
function getAssessment(
  question: QuizQuestion,
  answer: AnswerState,
  verdict: QuizVerdict | null | undefined,
) {
  const objective = hasObjectiveKey(question);
  if ((isMultipleChoice(question) || isMultipleSelect(question)) && !objective && !verdict?.final) {
    return { is_correct: false, result: "ungraded" as const };
  }
  const match = matchAnswer(question, answer);
  if (isFillInBlankQuizQuestion(question.question_type) && match === null && !verdict?.final) {
    return { is_correct: false, result: "ungraded" as const };
  }
  return resolveQuizAssessment({
    exactCorrect: match === true,
    objective,
    hasImages: answer.images.length > 0,
    verdict,
  });
}

function assessmentCorrectness(assessment: ReturnType<typeof getAssessment>): boolean | null {
  if (assessment.result === "ungraded" || assessment.result === "partial") return null;
  return assessment.is_correct;
}

export default function QuizViewer({
  questions,
  sessionId,
  turnId,
  language = "en",
}: QuizViewerProps) {
  const { t } = useTranslation();
  const followupController = useQuizFollowupController();
  // Read all follow-up threads so we can light up the "N messages" badge
  // and the per-chip dot indicator. Owned by QuizFollowupProvider so
  // QuizFollowupTabBody and QuizViewer stay in sync.
  const followupThreads = useAllFollowupThreads();
  const [idx, setIdx] = useState(0);
  const [answers, setAnswers] = useState<Record<number, AnswerState>>({});
  const editedAnswersRef = useRef(new Set<number>());
  const lastReportedSignatureRef = useRef("");

  const [entryIds, setEntryIds] = useState<Record<string, number>>({});
  const pendingSubmissions = useRef(new Map<
    string,
    { id: string; saved: Promise<{ entryId: number; attemptId: string } | undefined> }
  >());
  const [bookmarked, setBookmarked] = useState<Record<string, boolean>>({});
  // Captured from the notebook entry on lookup so QuizFollowupTabBody
  // can hydrate prior chat history when the follow-up tab opens.
  const [followupSessionIds, setFollowupSessionIds] = useState<
    Record<string, string>
  >({});
  const [categories, setCategories] = useState<NotebookCategory[]>([]);

  const [judgments, setJudgments] = useState<Record<number, JudgmentState>>({});
  const [answerViews, setAnswerViews] = useState<Record<number, AnswerView>>(
    {},
  );
  // Per-question collapsed state for the Reference / Judgment review
  // block. Default: expanded. Persists per question while the QuizViewer
  // instance is alive.
  const [reviewCollapsed, setReviewCollapsed] = useState<
    Record<number, boolean>
  >({});
  const judgeHandlesRef = useRef<Map<number, QuizJudgeHandle>>(new Map());
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(
    () => () => {
      judgeHandlesRef.current.forEach((handle) => handle.close());
      judgeHandlesRef.current.clear();
    },
    [],
  );

  const q = questions[idx];
  const ans = answers[idx] ?? EMPTY_ANSWER;
  const total = questions.length;
  const navigationProgress = total > 0 ? ((idx + 1) / total) * 100 : 0;
  const questionKey = q ? getQuestionKey(q, idx) : "";
  const completedCount = useMemo(
    () => Object.values(answers).filter((answer) => answer.submitted).length,
    [answers],
  );

  const updateAnswer = useCallback(
    (patch: Partial<AnswerState>) => {
      editedAnswersRef.current.add(idx);
      setAnswers((prev) => ({
        ...prev,
        [idx]: { ...(prev[idx] ?? EMPTY_ANSWER), ...patch },
      }));
    },
    [idx],
  );

  // ── Notebook integration ──────────────────────────────────────

  const refreshEntryId = useCallback(
    async (qKey: string, sId: string, questionIndex?: number) => {
      // No turn identity → no notebook reads. A turn-less lookup can only
      // resolve against another turn's rows (question ids are positional),
      // which is exactly the cross-quiz answer inheritance of #677.
      if (!turnId) return;
      try {
        const entry = await lookupNotebookEntry(sId, qKey, turnId);
        if (entry) {
          setEntryIds((prev) => ({ ...prev, [qKey]: entry.id }));
          setBookmarked((prev) => ({ ...prev, [qKey]: entry.bookmarked }));
          if (entry.followup_session_id) {
            setFollowupSessionIds((prev) => ({
              ...prev,
              [qKey]: entry.followup_session_id,
            }));
          }
          const persistedImages = (entry.user_answer_images ?? []).map(
            (image) => ({
              id: image.id || makeAnswerImageId(),
              base64: null,
              url: image.url || null,
              filename: image.filename || "answer.png",
              mime: image.mime_type || "image/png",
              previewUrl: null,
            }),
          );
          const storedVerdict = parseQuizVerdict(entry.ai_verdict);
          if (questionIndex !== undefined &&
              !editedAnswersRef.current.has(questionIndex) &&
              (entry.user_answer || persistedImages.length > 0)) {
            const restoredAnswer: AnswerState = {
              ...EMPTY_ANSWER,
              selected: entry.user_answer || null,
              typed: entry.user_answer || "",
              images: persistedImages,
              restoredVerdict: storedVerdict,
              quizAttemptId: entry.quiz_attempt_id ?? undefined,
              submitted: true,
            };
            setAnswers((prev) => {
              if (prev[questionIndex]?.submitted) return prev;
              return { ...prev, [questionIndex]: restoredAnswer };
            });
            // Older upserts could clear the verdict but retain another
            // attempt's prose. It cannot be attributed on a neutral binding.
            const question = questions[questionIndex];
            const legacyUnbound =
              !storedVerdict &&
              entry.result === "ungraded" &&
              question &&
              isFillInBlankQuizQuestion(question.question_type) &&
              matchAnswer(question, restoredAnswer) === null;
            if (!legacyUnbound && (entry.ai_judgment || storedVerdict)) {
              setJudgments((prev) => {
                const current = prev[questionIndex];
                if (current?.text || current?.isStreaming) return prev;
                return {
                  ...prev,
                  [questionIndex]: {
                    text: entry.ai_judgment ?? "",
                    isStreaming: false,
                    error: null,
                    verdict: storedVerdict,
                  },
                };
              });
            }
          }
        }
      } catch {
        /* entry may not exist yet */
      }
    },
    [questions, turnId],
  );

  useEffect(() => {
    if (!sessionId) return;
    questions.forEach((question, i) => {
      const key = getQuestionKey(question, i);
      void refreshEntryId(key, sessionId, i);
    });
  }, [sessionId, questions, refreshEntryId]);

  const handleToggleBookmark = useCallback(async () => {
    if (!q || !sessionId) return;
    const key = getQuestionKey(q, idx);
    const eId = entryIds[key];
    if (!eId) return;
    const next = !bookmarked[key];
    setBookmarked((prev) => ({ ...prev, [key]: next }));
    try {
      await updateNotebookEntry(eId, { bookmarked: next });
    } catch {
      setBookmarked((prev) => ({ ...prev, [key]: !next }));
    }
  }, [bookmarked, entryIds, idx, q, sessionId]);

  const loadCategories = useCallback(async () => {
    try {
      setCategories(await listCategories());
    } catch {
      /* ignore */
    }
  }, []);

  // Load the category list once, so the file-into menu opens already
  // populated. Guarded against a late response landing after unmount.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await listCategories();
        if (!cancelled) setCategories(next);
      } catch {
        /* ignore */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleAddToCategory = useCallback(
    async (catId: number) => {
      if (!q) return;
      const eId = entryIds[getQuestionKey(q, idx)];
      if (!eId) return;
      await addEntryToCategory(eId, catId);
      await loadCategories();
    },
    [entryIds, idx, loadCategories, q],
  );

  const handleCreateAndAdd = useCallback(
    async (name: string) => {
      if (!q) return;
      const eId = entryIds[getQuestionKey(q, idx)];
      if (!eId) return;
      const cat = await createCategory(name);
      await addEntryToCategory(eId, cat.id);
      await loadCategories();
    },
    [entryIds, idx, loadCategories, q],
  );

  const isChoice = q ? isMultipleChoice(q) : false;
  const isMultiSelect = q ? isMultipleSelect(q) : false;
  const isConcept = q ? isConceptQuizQuestion(q.question_type) : false;
  const isFillBlank = q ? isFillInBlankQuizQuestion(q.question_type) : false;
  const isGradable = q ? isAutoGradable(q) : false;
  // Fill-in-the-blank questions normally use exact text grading, but formulas
  // can be much easier to submit as a photo. Keep the existing image path for
  // open-ended questions and extend it to fill-in-the-blank questions only.
  const canAttachImage = isFillBlank || !isGradable;
  const currentUserAnswer = q ? getUserAnswer(q, ans) : "";
  const canShowCorrectness = isGradable && currentUserAnswer.length > 0;
  const currentJudgment = judgments[idx];

  const isCorrect = useMemo(() => {
    // An image-only fill-in-the-blank answer needs the multimodal AI judge;
    // exact string matching would otherwise label it incorrectly as wrong.
    if (!q || !ans.submitted || !canShowCorrectness) return null;
    return assessmentCorrectness(getAssessment(q, ans, judgments[idx]?.verdict));
  }, [ans, canShowCorrectness, idx, judgments, q]);

  // A final AI verdict on an answer exact matching could not accept replaces
  // the exact-match badge (the verdict summary shows the judged result).
  const judgedResult = q
    ? getAssessment(q, ans, judgments[idx]?.verdict).result
    : undefined;

  // Reported once per set of answers, using the submit-time grade or restored
  // verdict: each post
  // adds a ``[Quiz Performance]`` chat message, so a verdict that arrives
  // later is stored through the entry PATCH only (the server keeps it).
  const submittedResults = useMemo(
    () =>
      questions.flatMap((question, questionIdx) => {
        const answer = answers[questionIdx];
        if (!answer?.submitted) return [];
        return [
          {
            question_id: question.question_id,
            question: question.question,
            question_type: question.question_type,
            options: question.options ?? {},
            user_answer: getUserAnswer(question, answer),
            correct_answer: question.correct_answer,
            explanation: question.explanation ?? "",
            difficulty: question.difficulty ?? "",
            ...getAssessment(question, answer, answer.restoredVerdict),
          },
        ];
      }),
    [answers, questions],
  );

  useEffect(() => {
    // Reporting requires a turn identity: an empty ``turn_id`` write lands
    // in the shared legacy namespace, where the next quiz's identically
    // numbered questions would pick it up as their own answers (#677).
    if (!sessionId || !turnId || total === 0 || completedCount !== total)
      return;
    const signature = JSON.stringify(submittedResults);
    if (!signature || signature === lastReportedSignatureRef.current) return;
    lastReportedSignatureRef.current = signature;
    void recordQuizResults(sessionId, submittedResults, turnId)
      .then(() => {
        questions.forEach((question, i) => {
          void refreshEntryId(getQuestionKey(question, i), sessionId);
        });
      })
      .catch((error) => {
        console.error("Failed to record quiz results:", error);
        if (lastReportedSignatureRef.current === signature) {
          lastReportedSignatureRef.current = "";
        }
      });
  }, [
    completedCount,
    questions,
    refreshEntryId,
    sessionId,
    submittedResults,
    total,
    turnId,
  ]);

  const upsertSingleQuestion = useCallback(
    async (
      question: QuizQuestion,
      answer: AnswerState,
      questionIndex: number,
    ) => {
      if (!sessionId || !turnId) return;
      const key = getQuestionKey(question, questionIndex);
      try {
        const imagePayload = answer.images.map((image) => ({
          id: image.id,
          base64: image.base64 ?? undefined,
          url: image.url ?? undefined,
          filename: image.filename,
          mime_type: image.mime,
        }));
        const entry = await upsertNotebookEntry({
          session_id: sessionId,
          turn_id: turnId,
          question_id: question.question_id,
          question: question.question,
          question_type: question.question_type,
          options: question.options ?? {},
          correct_answer: question.correct_answer,
          explanation: question.explanation ?? "",
          difficulty: question.difficulty ?? "",
          user_answer: getUserAnswer(question, answer),
          user_answer_images: imagePayload,
          start_quiz_attempt: true,
          ...getAssessment(question, answer, null),
        });
        setEntryIds((prev) => ({ ...prev, [key]: entry.id }));
        setBookmarked((prev) => ({ ...prev, [key]: entry.bookmarked }));
        // Replace freshly-uploaded ``base64`` images with the
        // AttachmentStore URLs the server hands back, so subsequent
        // upserts don't re-upload the same bytes and the previews can
        // survive a page reload by falling through to ``url``.
        const persisted = entry.user_answer_images ?? [];
        if (persisted.length > 0) {
          setAnswers((prev) => {
            const current = prev[questionIndex];
            if (!current || current.submissionId !== answer.submissionId) return prev;
            const byId = new Map(persisted.map((image) => [image.id, image]));
            const nextImages = current.images.map((image) => {
              const match = byId.get(image.id);
              if (!match) return image;
              return {
                ...image,
                url: match.url || image.url,
                // Drop base64 once the server has the bytes.
                base64: null,
              };
            });
            return {
              ...prev,
              [questionIndex]: { ...current, images: nextImages },
            };
          });
        }
        if (entry.quiz_attempt_id) {
          return { entryId: entry.id, attemptId: entry.quiz_attempt_id };
        }
      } catch {
        /* best-effort */
      }
    },
    [sessionId, turnId],
  );

  const handleSubmit = () => {
    if (ans.submitted || !q) return;
    const key = getQuestionKey(q, idx);
    const id = randomUuid();
    const newAnswer = { ...ans, submitted: true, submissionId: id };
    updateAnswer(newAnswer);
    // Keep explicit submissions in order even when an earlier image upload
    // is still pending. A judge captures this particular save, not the latest ID.
    const previous = pendingSubmissions.current.get(key)?.saved ?? Promise.resolve();
    const saved = previous.then(() => upsertSingleQuestion(q, newAnswer, idx));
    pendingSubmissions.current.set(key, { id, saved });
  };

  const handleReset = () => {
    // Reset typed/selected state but keep an attached image so the learner
    // doesn't have to re-upload it when retrying.
    updateAnswer({
      selected: null, typed: "", submitted: false, restoredVerdict: null,
      quizAttemptId: undefined, submissionId: undefined,
    });
    setJudgments((prev) => {
      const next = { ...prev };
      delete next[idx];
      return next;
    });
    setAnswerViews((prev) => {
      const next = { ...prev };
      delete next[idx];
      return next;
    });
    const existing = judgeHandlesRef.current.get(idx);
    if (existing) {
      existing.close();
      judgeHandlesRef.current.delete(idx);
    }
  };

  const handlePickImageClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleImageChange = useCallback(
    async (event: ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? []);
      // Reset the input so re-selecting the same file fires onChange again.
      event.target.value = "";
      if (files.length === 0) return;

      const newImages: AnswerImage[] = [];
      for (const file of files) {
        if (!file.type.startsWith("image/")) continue;
        try {
          const { base64, mime, name } = await readFileAsBase64(file);
          newImages.push({
            id: makeAnswerImageId(),
            base64,
            url: null,
            filename: name,
            mime,
            previewUrl: URL.createObjectURL(file),
          });
        } catch {
          /* skip this file — user can retry */
        }
      }
      if (newImages.length === 0) return;

      const prev = answers[idx] ?? EMPTY_ANSWER;
      updateAnswer({ images: [...prev.images, ...newImages] });
    },
    [answers, idx, updateAnswer],
  );

  const handleRemoveImage = useCallback(
    (imageId: string) => {
      const prev = answers[idx] ?? EMPTY_ANSWER;
      const remaining: AnswerImage[] = [];
      for (const image of prev.images) {
        if (image.id === imageId) {
          if (image.previewUrl) {
            try {
              URL.revokeObjectURL(image.previewUrl);
            } catch {
              /* ignore */
            }
          }
          continue;
        }
        remaining.push(image);
      }
      updateAnswer({ images: remaining });
    },
    [answers, idx, updateAnswer],
  );

  const handleAiJudge = useCallback(() => {
    if (!q) return;
    const answer = answers[idx] ?? EMPTY_ANSWER;
    const userAnswer = getUserAnswer(q, answer);
    if (!userAnswer && answer.images.length === 0) return;
    const key = getQuestionKey(q, idx);
    const submission = pendingSubmissions.current.get(key);
    const entry = answer.submissionId
      ? (submission?.id === answer.submissionId ? submission.saved : Promise.resolve(undefined))
      : Promise.resolve({ entryId: entryIds[key], attemptId: answer.quizAttemptId });

    // Cancel any in-flight judge for this question before starting a new run.
    const existing = judgeHandlesRef.current.get(idx);
    if (existing) {
      existing.close();
      judgeHandlesRef.current.delete(idx);
    }

    setJudgments((prev) => ({
      ...prev,
      [idx]: { text: "", isStreaming: true, error: null, verdict: null },
    }));
    let verdict: QuizVerdict | null = null;
    setAnswerViews((prev) => ({ ...prev, [idx]: "judgment" }));

    // Pass the UI language through; the backend falls back to English for
    // any language it has no judge prompt for. Collapsing to "en" here
    // meant a Ukrainian quiz was always graded in English.
    const judgeLanguage = normalizeLanguage(language);

    const handle = startQuizJudge(
      {
        question: q.question,
        question_type: q.question_type ?? "",
        options: q.options ?? null,
        correct_answer: q.correct_answer ?? "",
        explanation: q.explanation ?? "",
        user_answer: userAnswer,
        user_answer_images: answer.images.map((image) => ({
          base64: image.base64,
          url: image.url,
          filename: image.filename,
          mime_type: image.mime,
        })),
        language: judgeLanguage,
      },
      {
        onChunk: (chunk) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: { ...current, text: current.text + chunk },
            };
          });
        },
        onVerdict: (next) => {
          verdict = next;
          setJudgments((prev) => ({
            ...prev,
            [idx]: { ...(prev[idx] ?? EMPTY_JUDGMENT), verdict: next },
          }));
        },
        onDone: (finalText) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: {
                ...current,
                text: finalText || current.text,
                isStreaming: false,
              },
            };
          });
          judgeHandlesRef.current.delete(idx);
          // Persist the AI judgment text on the notebook entry so it
          // survives a page refresh. Best-effort — a failed write just
          // means the next reload won't have the judgment cached.
          if (finalText.trim().length > 0 || verdict) {
            const assessment = q ? getAssessment(q, answer, verdict) : null;
            // Preserve completed prose from a text-only judge response without
            // treating it as a grade or confusing it with legacy orphaned text.
            const storedVerdict: QuizVerdict | null = verdict ?? (
              q && isFillInBlankQuizQuestion(q.question_type) && matchAnswer(q, answer) === null
                ? {
                    result: "ungraded", is_correct: null, final: false,
                    confidence: 0, steps: [], reason: "missing_verdict",
                  }
                : null
            );
            void entry.then((target) => {
              if (target?.entryId === undefined) return;
              return updateNotebookEntry(target.entryId, {
                ...(target.attemptId ? { quiz_attempt_id: target.attemptId } : {}),
                ai_judgment: finalText,
                ...(storedVerdict ? { ai_verdict: storedVerdict } : {}),
                ...(verdict?.final && assessment
                  ? {
                      is_correct: assessment.is_correct,
                      result:
                        assessment.result ??
                        (assessment.is_correct ? "correct" : "incorrect"),
                    }
                  : {}),
              });
            }).catch(() => {});
          }
        },
        onError: (message) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: { ...current, isStreaming: false, error: message },
            };
          });
          judgeHandlesRef.current.delete(idx);
        },
      },
    );
    judgeHandlesRef.current.set(idx, handle);
  }, [answers, entryIds, idx, language, q]);

  const handleStopAiJudge = useCallback(() => {
    judgeHandlesRef.current.get(idx)?.cancel();
    judgeHandlesRef.current.delete(idx);
  }, [idx]);

  const handleToggleAnswerView = useCallback(
    (view: AnswerView) => {
      setAnswerViews((prev) => ({ ...prev, [idx]: view }));
    },
    [idx],
  );

  // ── Follow-up (right-side viewer tab) ─────────────────────────
  //
  // Clicking "Follow-up" no longer expands an in-place panel — it opens
  // a dedicated tab in the SessionViewerPanel on the right, where a
  // chat-page-style UI runs the full ``chat`` capability against a
  // session that pins this question + answer + judgment as fixed
  // context. State for that chat lives in ``QuizFollowupProvider`` so
  // it survives tab toggles and is also reflected in this card's
  // message-count badge.

  const handleOpenFollowup = useCallback(() => {
    if (!q) return;
    const key = getQuestionKey(q, idx);
    const answer = answers[idx] ?? EMPTY_ANSWER;
    const judgment = judgments[idx] ?? EMPTY_JUDGMENT;
    followupController.openFollowupTab({
      questionKey: key,
      question: q,
      userAnswer: getUserAnswer(q, answer),
      isCorrect: answer.submitted && (isAutoGradable(q) || judgment.verdict?.final)
        ? assessmentCorrectness(getAssessment(q, answer, judgment.verdict))
        : null,
      answerImages: answer.images.map((image) => ({
        id: image.id,
        base64: image.base64,
        url: image.url,
        filename: image.filename,
        mime: image.mime,
        previewUrl: image.previewUrl,
      })),
      aiJudgment: judgment.text,
      parentQuizSessionId: sessionId ?? null,
      notebookEntryId: entryIds[key] ?? null,
      followupSessionId: followupSessionIds[key] ?? null,
      language,
      tabLabel: `Q${idx + 1} · ${t("Follow-up")}`,
    });
  }, [
    answers,
    entryIds,
    followupController,
    followupSessionIds,
    idx,
    judgments,
    language,
    q,
    sessionId,
    t,
  ]);

  if (!q) return null;

  const currentEntryId = entryIds[questionKey];
  const currentBookmarked = bookmarked[questionKey] ?? false;

  return (
    <div
      data-chat-grow="quiz"
      className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)]"
    >
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2">
        <Tooltip label={t("Previous")}>
          <button
            type="button"
            onClick={() => setIdx((value) => Math.max(0, value - 1))}
            disabled={idx === 0}
            aria-label={t("Previous")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--muted)]/60 text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--primary)] hover:bg-[var(--primary)]/10 hover:text-[var(--primary)] disabled:cursor-not-allowed disabled:border-[var(--border)] disabled:bg-transparent disabled:text-[var(--muted-foreground)] disabled:opacity-40 disabled:hover:bg-transparent"
          >
            <ChevronLeft size={18} strokeWidth={2.5} />
          </button>
        </Tooltip>
        <span className="text-[11px] font-semibold text-[var(--muted-foreground)]">
          {completedCount}/{total}
        </span>
        <div className="flex flex-1 flex-wrap gap-1">
          {questions.map((question, questionIndex) => {
            const answer = answers[questionIndex];
            const isCurrent = questionIndex === idx;
            const done = answer?.submitted;
            const hasThread =
              Boolean(
                followupThreads[getQuestionKey(question, questionIndex)]
                  ?.sessionId,
              ) ||
              Boolean(
                followupThreads[getQuestionKey(question, questionIndex)]
                  ?.messages.length,
              );
            // Color the chip by correctness for auto-gradable types
            // (choice, concept, fill_in_blank). For open-ended types
            // (short_answer / written / coding) we'd be guessing — keep
            // the neutral "completed" tint so we don't mark a thoughtful
            // answer red just because it doesn't match the reference
            // string verbatim.
            const autoGradable = isAutoGradable(question);
            const hasAutoGradableAnswer =
              !!answer && getUserAnswer(question, answer).length > 0;
            const assessed = done && answer && autoGradable && hasAutoGradableAnswer
              ? assessmentCorrectness(getAssessment(question, answer, judgments[questionIndex]?.verdict))
              : null;
            const correctness = assessed === null ? null : assessed ? "correct" : "incorrect";
            const baseChip =
              "flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-semibold transition-all";
            const chipClass = isCurrent
              ? `${baseChip} bg-[var(--primary)] text-white shadow-sm`
              : correctness === "correct"
                ? `${baseChip} bg-green-100 text-green-700 hover:bg-green-200 dark:bg-green-900/40 dark:text-green-300`
                : correctness === "incorrect"
                  ? `${baseChip} bg-red-100 text-red-700 hover:bg-red-200 dark:bg-red-900/40 dark:text-red-300`
                  : done
                    ? `${baseChip} bg-[var(--primary)]/15 text-[var(--primary)]`
                    : `${baseChip} bg-[var(--muted)] text-[var(--muted-foreground)] hover:bg-[var(--border)]`;
            return (
              <button
                key={question.question_id || questionIndex}
                onClick={() => setIdx(questionIndex)}
                className={chipClass}
              >
                {/* For graded auto-gradable questions we *replace* the ✓
                    with the sequence number — the color is the
                    completion signal, and the digit lets the learner
                    navigate to a specific question by index. The
                    followup-thread dot still rides along when the
                    learner asked a follow-up about this question. */}
                {done && !isCurrent && !autoGradable ? (
                  hasThread ? (
                    <span className="relative inline-flex">
                      <Check size={10} />
                      <span className="absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full bg-[var(--primary)]" />
                    </span>
                  ) : (
                    <Check size={10} />
                  )
                ) : hasThread && done && !isCurrent ? (
                  <span className="relative inline-flex">
                    {questionIndex + 1}
                    <span className="absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full bg-[var(--primary)]" />
                  </span>
                ) : (
                  questionIndex + 1
                )}
              </button>
            );
          })}
        </div>
        <Tooltip label={t("Next")}>
          <button
            type="button"
            onClick={() => setIdx((value) => Math.min(total - 1, value + 1))}
            disabled={idx === total - 1}
            aria-label={t("Next")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--muted)]/60 text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--primary)] hover:bg-[var(--primary)]/10 hover:text-[var(--primary)] disabled:cursor-not-allowed disabled:border-[var(--border)] disabled:bg-transparent disabled:text-[var(--muted-foreground)] disabled:opacity-40 disabled:hover:bg-transparent"
          >
            <ChevronRight size={18} strokeWidth={2.5} />
          </button>
        </Tooltip>
      </div>
      <div className="h-0.5 bg-[var(--muted)]">
        <div
          className="h-full bg-[var(--primary)] transition-all duration-300"
          style={{ width: `${navigationProgress}%` }}
        />
      </div>

      <div className="px-4 py-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium uppercase text-[var(--muted-foreground)]">
              Q{idx + 1}
            </span>
            {q.difficulty && (
              <span
                className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                  q.difficulty === "hard"
                    ? "bg-red-50 text-red-600 dark:bg-red-950/30 dark:text-red-400"
                    : q.difficulty === "medium"
                      ? "bg-amber-50 text-amber-600 dark:bg-amber-950/30 dark:text-amber-400"
                      : "bg-green-50 text-green-600 dark:bg-green-950/30 dark:text-green-400"
                }`}
              >
                {t(DIFFICULTY_LABEL_KEYS[q.difficulty] ?? q.difficulty)}
              </span>
            )}
            <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
              {t(
                QUIZ_TYPE_LABEL_KEYS[
                  normalizeQuizQuestionType(q.question_type)
                ],
              )}
            </span>
          </div>

          {ans.submitted && (
            <div className="relative flex items-center gap-1">
              <Tooltip
                label={
                  currentBookmarked ? t("Unmark question") : t("Mark question")
                }
              >
                <button
                  type="button"
                  onClick={handleToggleBookmark}
                  disabled={!currentEntryId}
                  aria-label={
                    currentBookmarked
                      ? t("Unmark question")
                      : t("Mark question")
                  }
                  className={`rounded-lg p-1.5 transition-all disabled:opacity-30 ${
                    currentBookmarked
                      ? "scale-110 text-amber-500 dark:text-amber-400"
                      : "text-[var(--muted-foreground)] hover:text-amber-500 dark:hover:text-amber-400"
                  }`}
                >
                  <Bookmark
                    size={18}
                    strokeWidth={currentBookmarked ? 2.5 : 1.8}
                    fill={currentBookmarked ? "currentColor" : "none"}
                  />
                </button>
              </Tooltip>
              <CategoryMenu
                categories={categories}
                disabled={!currentEntryId}
                onPick={handleAddToCategory}
                onCreate={handleCreateAndAdd}
              />
              <Tooltip label={t("Follow-up Chat")}>
                <button
                  type="button"
                  onClick={handleOpenFollowup}
                  className="ml-1 inline-flex items-center gap-1 rounded-lg border border-[var(--primary)]/60 bg-[var(--primary)]/10 px-2 py-1 text-[12px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/15"
                >
                  <MessageSquarePlus size={13} />
                  {t("Follow-up")}
                  {(() => {
                    const tcount =
                      followupThreads[questionKey]?.messages.filter(
                        (m) => m.role !== "system",
                      ).length ?? 0;
                    return tcount > 0 ? (
                      <span className="rounded-full bg-[var(--primary)]/25 px-1.5 py-0 text-[10px]">
                        {tcount}
                      </span>
                    ) : null;
                  })()}
                </button>
              </Tooltip>
            </div>
          )}
        </div>

        <div className="mb-3 text-[14px] leading-relaxed">
          <MarkdownRenderer
            content={q.question}
            variant="prose"
            className="text-[var(--foreground)]"
            enableMath
          />
        </div>

        {isChoice || isMultiSelect ? (
          <div className="space-y-1.5">
            {isMultiSelect && (
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]/70">
                {t("Select all that apply.")}
              </div>
            )}
            {Object.entries(q.options!).map(([key, text]) => {
              const selectedKeys = parseOptionKeys(ans.selected ?? "");
              const isSelected = isMultiSelect
                ? selectedKeys.includes(key.toUpperCase())
                : ans.selected === key;
              const correctKey = resolveObjectiveChoiceKey(q);
              // Multiple-select has no single correctKey; feedback styling
              // keys off the validated answer set instead, so a wrong pick
              // (B against A,C) paints red while an unselected option (D)
              // stays neutral. An unvalidated set paints nothing wrong.
              const correctKeys = isMultiSelect
                ? parseOptionKeys(q.correct_answer)
                : [];
              const hasValidatedAnswer = isMultiSelect
                ? correctKeys.length >= 2 &&
                  correctKeys.every((k) => k in (q.options ?? {}))
                : !!correctKey;
              const isCorrectOption = isMultiSelect
                ? correctKeys.includes(key.toUpperCase())
                : key.toUpperCase() === correctKey;
              const showFeedback = ans.submitted;

              let optionClass =
                "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:border-[var(--primary)]/30 hover:bg-[var(--primary)]/[0.02]";

              if (isSelected && !showFeedback) {
                optionClass =
                  "border-[var(--primary)] bg-[var(--primary)]/[0.06] text-[var(--foreground)] ring-1 ring-[var(--primary)]/20";
              } else if (showFeedback && isCorrectOption) {
                optionClass =
                  "border-green-500 bg-green-50 text-green-800 dark:bg-green-950/20 dark:text-green-300 dark:border-green-700";
              } else if (showFeedback && hasValidatedAnswer && isSelected && !isCorrectOption) {
                optionClass =
                  "border-red-400 bg-red-50 text-red-700 dark:bg-red-950/20 dark:text-red-300 dark:border-red-700";
              }

              return (
                <button
                  key={key}
                  aria-pressed={isMultiSelect ? isSelected : undefined}
                  disabled={ans.submitted}
                  onClick={() =>
                    updateAnswer({
                      selected: isMultiSelect
                        ? parseOptionKeys(
                            isSelected
                              ? selectedKeys.filter(
                                  (k) => k !== key.toUpperCase(),
                                )
                              : [...selectedKeys, key.toUpperCase()],
                          ).join(",") || null
                        : key,
                    })
                  }
                  className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2 text-left text-[13px] transition-all ${optionClass}`}
                >
                  <span
                    className={`mt-[1px] flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-bold ${
                      isSelected && !showFeedback
                        ? "border-[var(--primary)] bg-[var(--primary)] text-white"
                        : showFeedback && isCorrectOption
                          ? "border-green-500 bg-green-500 text-white"
                          : showFeedback && hasValidatedAnswer && isSelected && !isCorrectOption
                            ? "border-red-400 bg-red-400 text-white"
                            : "border-[var(--border)] text-[var(--muted-foreground)]"
                    }`}
                  >
                    {showFeedback && isCorrectOption ? (
                      <Check size={11} />
                    ) : (
                      key
                    )}
                  </span>
                  {/* Wrap prose and long code tokens; keep unbreakable math
                      reachable without overflowing the choice row. */}
                  <div className="min-w-0 overflow-x-auto overscroll-x-contain [overflow-wrap:anywhere] leading-relaxed">
                    <MarkdownRenderer
                      content={text}
                      variant="compact"
                      enableMath
                    />
                  </div>
                </button>
              );
            })}
          </div>
        ) : isConcept ? (
          // Concept (true/false) — two large buttons.
          (() => {
            const correctTF = resolveConceptAnswer(q.correct_answer);
            const showFeedback = ans.submitted;
            const renderTFButton = (key: "true" | "false", label: string) => {
              const isSelected = ans.selected === key;
              const isCorrect = correctTF === key;
              let cls =
                "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:border-[var(--primary)]/30";
              if (isSelected && !showFeedback) {
                cls =
                  "border-[var(--primary)] bg-[var(--primary)]/[0.08] text-[var(--foreground)] ring-1 ring-[var(--primary)]/25";
              } else if (showFeedback && isCorrect) {
                cls =
                  "border-green-500 bg-green-50 text-green-800 dark:bg-green-950/20 dark:text-green-300 dark:border-green-700";
              } else if (showFeedback && isSelected && !isCorrect) {
                cls =
                  "border-red-400 bg-red-50 text-red-700 dark:bg-red-950/20 dark:text-red-300 dark:border-red-700";
              }
              return (
                <button
                  key={key}
                  type="button"
                  disabled={ans.submitted}
                  onClick={() => updateAnswer({ selected: key })}
                  className={`flex flex-1 items-center justify-center gap-2 rounded-lg border px-3 py-3 text-[14px] font-semibold transition-all ${cls}`}
                >
                  {label}
                </button>
              );
            };
            return (
              <div className="flex gap-2">
                {renderTFButton("true", t("True"))}
                {renderTFButton("false", t("False"))}
              </div>
            );
          })()
        ) : isFillBlank ? (
          // Fill-in-the-blank — single-line input. The question text
          // already contains the literal ``____`` placeholder which the
          // learner sees in the rendered question above; this is just
          // where they type the missing word/phrase.
          <div>
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]/70">
              {t("Fill in the Blank")}
            </div>
            <input
              type="text"
              value={ans.typed}
              onChange={(event) => updateAnswer({ typed: event.target.value })}
              disabled={ans.submitted}
              placeholder={t("Type your answer...")}
              className={`w-full rounded-lg border px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--muted-foreground)] ${
                ans.submitted
                  ? "border-[var(--border)] bg-[var(--muted)] text-[var(--foreground)]"
                  : "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] focus:border-[var(--primary)]/40"
              }`}
            />
          </div>
        ) : (
          // Free-text branches: short_answer / written / coding.
          // Different default heights so essay-style "written" has more
          // room than a concept-style short answer.
          <div>
            <textarea
              value={ans.typed}
              onChange={(event) => updateAnswer({ typed: event.target.value })}
              disabled={ans.submitted}
              rows={
                q.question_type === "coding"
                  ? 6
                  : q.question_type === "written"
                    ? 5
                    : 3
              }
              placeholder={
                q.question_type === "coding"
                  ? t("Write your code here...")
                  : t("Type your answer...")
              }
              className={`w-full resize-y rounded-lg border px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--muted-foreground)] ${
                ans.submitted
                  ? "border-[var(--border)] bg-[var(--muted)] text-[var(--foreground)]"
                  : "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] focus:border-[var(--primary)]/40"
              } ${q.question_type === "coding" ? "font-mono" : ""}`}
            />
          </div>
        )}

        {/* Image-as-answer attachment — offered for open-ended questions and
            fill-in-the-blank questions, where formulas may be cumbersome to
            type. Choice and concept questions keep their direct controls. */}
        {canAttachImage && (
          <div className="mt-2 space-y-2">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              multiple
              onChange={(event) => void handleImageChange(event)}
              className="hidden"
            />
            {ans.images.length > 0 && (
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
                {ans.images.map((image) => {
                  const previewSrc =
                    image.previewUrl ?? resolveImageSrc(image.url);
                  return (
                    <div
                      key={image.id}
                      className="group relative overflow-hidden rounded-md border border-[var(--border)] bg-[var(--background)]"
                    >
                      {previewSrc ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={previewSrc}
                          alt={image.filename}
                          className="h-24 w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-24 w-full items-center justify-center text-[10px] text-[var(--muted-foreground)]">
                          {image.filename}
                        </div>
                      )}
                      <div className="absolute inset-x-0 bottom-0 truncate bg-black/45 px-1.5 py-0.5 text-[10px] text-white">
                        {image.filename}
                      </div>
                      {!ans.submitted && (
                        <span className="absolute right-1 top-1 opacity-0 transition-opacity group-hover:opacity-100">
                          <Tooltip label={t("Remove image")}>
                            <button
                              type="button"
                              onClick={() => handleRemoveImage(image.id)}
                              aria-label={t("Remove image")}
                              className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-black/55 text-white"
                            >
                              <X size={11} />
                            </button>
                          </Tooltip>
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {!ans.submitted && (
              <button
                type="button"
                onClick={handlePickImageClick}
                className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)] hover:text-[var(--primary)]"
              >
                <ImagePlus size={13} />
                {ans.images.length === 0
                  ? t("Attach an image as your answer")
                  : t("Add another image")}
              </button>
            )}
          </div>
        )}

        {ans.submitted &&
          isFillBlank &&
          judgedResult === "ungraded" &&
          (currentJudgment?.isStreaming ||
            (!currentJudgment?.text && !currentJudgment?.error && !currentJudgment?.verdict)) &&
          matchAnswer(q, ans) === null && (
            <div role="status" className="mt-3 rounded-lg bg-[var(--muted)] px-3 py-2 text-[12px]">
              <p className="font-semibold">{t("Not Graded")}</p>
              <p className="text-[var(--muted-foreground)]">
                {currentJudgment?.isStreaming
                  ? t("Judging...")
                  : t("Review your answer and retry, or use AI Judge.")}
              </p>
            </div>
          )}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {!ans.submitted ? (
            <button
              onClick={handleSubmit}
              disabled={(() => {
                if (isChoice || isMultiSelect || isConcept)
                  return !ans.selected;
                // For free-text / fill-blank, accept either a typed answer or
                // an image when this question type supports image answers.
                if (ans.typed.trim()) return false;
                if (canAttachImage && ans.images.length > 0) return false;
                return true;
              })()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-white transition-opacity disabled:opacity-30"
            >
              <Eye size={13} />
              {t("Check Answer")}
            </button>
          ) : (
            <>
              {isGradable && isCorrect !== null && !judgedResult && (
                <span
                  className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                    isCorrect
                      ? "bg-green-100 text-green-700 dark:bg-green-950/30 dark:text-green-400"
                      : "bg-red-100 text-red-700 dark:bg-red-950/30 dark:text-red-400"
                  }`}
                >
                  {isCorrect ? t("Correct") : t("Incorrect")}
                </span>
              )}
              <button
                onClick={handleReset}
                className="inline-flex items-center gap-1 rounded-lg bg-[var(--muted)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
              >
                <RotateCcw size={11} />
                {t("Retry")}
              </button>
              {(() => {
                const j = judgments[idx] ?? EMPTY_JUDGMENT;
                const hasJudgment = j.text.length > 0 || j.error !== null;
                return (
                  <button
                    onClick={j.isStreaming ? handleStopAiJudge : handleAiJudge}
                    className="inline-flex items-center gap-1 rounded-lg border border-[var(--primary)]/60 bg-[var(--primary)]/10 px-2.5 py-1.5 text-[12px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/15 disabled:opacity-50"
                  >
                    {j.isStreaming ? (
                      <Square size={10} fill="currentColor" />
                    ) : (
                      <Sparkles size={11} />
                    )}
                    {j.isStreaming
                      ? t("Stop judging")
                      : hasJudgment
                        ? t("Re-judge")
                        : t("AI Judge")}
                  </button>
                );
              })()}
            </>
          )}
        </div>

        {ans.submitted &&
          (() => {
            const judgment = judgments[idx] ?? EMPTY_JUDGMENT;
            const hasJudgment =
              judgment.text.length > 0 ||
              judgment.error !== null ||
              judgment.isStreaming;
            // Default to the reference tab; flip to the judgment tab when
            // the learner first triggers a judge run (set in handleAiJudge).
            const view: AnswerView =
              answerViews[idx] ?? (hasJudgment ? "judgment" : "reference");
            const showReferenceAnswer =
              !isChoice && !isMultiSelect && !isConcept && !!q.correct_answer;
            const showAnyReference = showReferenceAnswer || !!q.explanation;
            if (!showAnyReference && !hasJudgment) return null;

            const collapsed = reviewCollapsed[idx] === true;
            const toggleCollapsed = () =>
              setReviewCollapsed((prev) => ({ ...prev, [idx]: !collapsed }));

            return (
              <div className="mt-3 space-y-2 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2.5">
                {/* Header bar — when there's no tab strip (only one of
                    reference/judgment is showing) we still render this so
                    the collapse chevron has a home. */}
                {hasJudgment && showAnyReference ? (
                  <div className="flex items-center gap-1 border-b border-[var(--border)]/70 pb-1.5">
                    <button
                      type="button"
                      onClick={() => handleToggleAnswerView("reference")}
                      className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        view === "reference"
                          ? "bg-[var(--primary)]/12 text-[var(--primary)]"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {t("Reference Answer")}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleToggleAnswerView("judgment")}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        view === "judgment"
                          ? "bg-[var(--primary)]/12 text-[var(--primary)]"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      <Sparkles size={10} />
                      {t("AI Judgment")}
                      {judgment.isStreaming && (
                        <Loader2 size={10} className="animate-spin" />
                      )}
                    </button>
                    <Tooltip label={collapsed ? t("Expand") : t("Collapse")}>
                      <button
                        type="button"
                        onClick={toggleCollapsed}
                        aria-label={collapsed ? t("Expand") : t("Collapse")}
                        className="ml-auto inline-flex h-5 w-5 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                      >
                        <ChevronDown
                          size={13}
                          className={`transition-transform ${collapsed ? "-rotate-90" : ""}`}
                        />
                      </button>
                    </Tooltip>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={toggleCollapsed}
                    className="flex w-full items-center gap-1 pb-1.5 text-left"
                  >
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                      {hasJudgment ? t("AI Judgment") : t("Reference Answer")}
                    </span>
                    <ChevronDown
                      size={13}
                      className={`ml-auto text-[var(--muted-foreground)] transition-transform ${
                        collapsed ? "-rotate-90" : ""
                      }`}
                    />
                  </button>
                )}

                {collapsed ? null : hasJudgment && view === "judgment" ? (
                  <div>
                    <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                      <Sparkles size={10} />
                      {t("AI Judgment")}
                      {judgment.isStreaming && (
                        <Loader2
                          size={10}
                          className="animate-spin text-[var(--primary)]"
                        />
                      )}
                    </div>
                    {judgment.verdict && !judgment.isStreaming && (
                      <QuizVerdictSummary
                        verdict={judgment.verdict}
                        // Exact matching decided: no contradicting badge.
                        showResult={judgedResult !== undefined}
                      />
                    )}
                    {judgment.error ? (
                      <div className="rounded-md border border-red-200 bg-red-50 px-2 py-1 text-[12px] text-red-700 dark:border-red-950/50 dark:bg-red-950/20 dark:text-red-300">
                        {judgment.error}
                      </div>
                    ) : judgment.text ? (
                      <div className="text-[13px] leading-relaxed text-[var(--foreground)]">
                        <MarkdownRenderer
                          content={judgment.text}
                          variant="prose"
                          enableMath
                        />
                      </div>
                    ) : (
                      <div className="text-[12px] text-[var(--muted-foreground)]">
                        {t("Judging...")}
                      </div>
                    )}
                  </div>
                ) : (
                  <>
                    {showReferenceAnswer && (
                      <div>
                        <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                          {t("Reference Answer")}
                        </div>
                        <div className="text-[13px] leading-relaxed text-[var(--foreground)]">
                          <MarkdownRenderer
                            content={
                              q.question_type === "coding" &&
                              !q.correct_answer.trimStart().startsWith("```")
                                ? `\`\`\`python\n${q.correct_answer}\n\`\`\``
                                : q.correct_answer
                            }
                            variant="prose"
                            enableMath
                          />
                        </div>
                      </div>
                    )}
                    {q.explanation && (
                      <div>
                        <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                          {t("Explanation")}
                        </div>
                        <div className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                          <MarkdownRenderer
                            content={q.explanation}
                            variant="prose"
                            enableMath
                          />
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            );
          })()}
      </div>
    </div>
  );
}
