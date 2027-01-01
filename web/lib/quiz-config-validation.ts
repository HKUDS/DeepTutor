import { SUPPORTED_DOC_EXTS } from "@/lib/doc-attachments";
import { isAnswerAttachment } from "@/features/chat/inline-answers/answer-attachment";
import { isQuoteAttachment } from "@/lib/quote-attachments";
import {
  QUIZ_COUNT_MAX,
  QUIZ_PAPER_QUESTIONS_MAX,
  minQuizCount,
  type DeepQuestionFormConfig,
} from "@/lib/quiz-types";

export type QuizConfigIssue =
  | { field: "count" | "max"; reason: "range"; min: number; max: number }
  | { field: "count"; reason: "types"; min: number }
  | { field: "paper"; reason: "missing" };

/**
 * Read what was typed into a count field. Full-width digits from an input
 * method count as digits; anything that is not a whole number is 0, which no
 * count field accepts.
 */
export function parseCountText(text: string): number {
  const normalized = text.normalize("NFKC").trim();
  return /^\d+$/.test(normalized) ? Number(normalized) : 0;
}

const inRange = (value: number, min: number, max: number) =>
  Number.isInteger(value) && value >= min && value <= max;

/**
 * Everything that would make the server refuse this quiz.
 *
 * `hasPaper` covers the sources outside the form: the PDF picked in the panel
 * and documents attached to the message. Mimic mode has no default source, so
 * without one of those or a parsed folder the turn ends in an error.
 */
export function quizConfigIssues(
  cfg: DeepQuestionFormConfig,
  hasPaper: boolean,
): QuizConfigIssue[] {
  if (cfg.mode === "mimic") {
    const issues: QuizConfigIssue[] = [];
    if (!hasPaper && !cfg.paper_path.trim()) {
      issues.push({ field: "paper", reason: "missing" });
    }
    if (!inRange(cfg.max_questions, 1, QUIZ_PAPER_QUESTIONS_MAX)) {
      issues.push({
        field: "max",
        reason: "range",
        min: 1,
        max: QUIZ_PAPER_QUESTIONS_MAX,
      });
    }
    return issues;
  }
  const min = minQuizCount(cfg);
  if (inRange(cfg.num_questions, min, QUIZ_COUNT_MAX)) return [];
  if (inRange(cfg.num_questions, 1, min - 1)) {
    return [{ field: "count", reason: "types", min }];
  }
  return [{ field: "count", reason: "range", min, max: QUIZ_COUNT_MAX }];
}

type PaperAttachment = { type?: string; filename?: string; mimeType?: string };

/** The server's own test for a PDF: name, attachment type or MIME type. */
export function isPdfAttachment(item: PaperAttachment): boolean {
  return (
    item.type === "pdf" ||
    item.mimeType === "application/pdf" ||
    (item.filename ?? "").toLowerCase().endsWith(".pdf")
  );
}

/**
 * The server picks the text of other documents by extension alone, and a name
 * that is nothing but one (".env") has none to it.
 */
function hasReadableExtension(filename = ""): boolean {
  const dot = filename.lastIndexOf(".");
  return (
    dot > 0 &&
    (SUPPORTED_DOC_EXTS as readonly string[]).includes(
      filename.slice(dot).toLowerCase(),
    )
  );
}

/**
 * Whether the message carries a document the server can mimic: a PDF is parsed
 * as the paper, any other readable document is used as the style source.
 * Images and quoted passages are not.
 */
export function hasPaperAttachment(
  attachments: ReadonlyArray<PaperAttachment>,
): boolean {
  return attachments.some(
    (item) =>
      !isQuoteAttachment(item) &&
      !isAnswerAttachment(item) &&
      (isPdfAttachment(item) || hasReadableExtension(item.filename)),
  );
}
