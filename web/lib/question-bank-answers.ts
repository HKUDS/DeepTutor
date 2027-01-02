/** Prefer the recorded assessment result over the legacy binary projection. */
export function questionResult(entry: { result?: string; is_correct: boolean }): string {
  return entry.result || (entry.is_correct ? "correct" : "incorrect");
}

export function questionResultBadge(entry: { result?: string; is_correct: boolean }): {
  label: string;
  className: string;
} {
  switch (questionResult(entry)) {
    case "partial":
      return { label: "Partially Correct", className: "bg-amber-100 text-amber-700 dark:bg-amber-950/30 dark:text-amber-400" };
    case "voided":
    case "ungraded":
      return { label: "Not Graded", className: "bg-[var(--muted)] text-[var(--muted-foreground)]" };
    case "correct":
      return { label: "Correct", className: "bg-green-100 text-green-700 dark:bg-green-950/30 dark:text-green-400" };
    default:
      return { label: "Incorrect", className: "bg-red-100 text-red-700 dark:bg-red-950/30 dark:text-red-400" };
  }
}

/** Fold letters and option text so choice matching is not whitespace-sensitive. */
function foldedAnswer(value: string): string {
  return value.trim().replace(/\s+/g, " ").toUpperCase();
}

/**
 * Match across the whole card so an option label takes precedence over legacy
 * answer text. Ambiguous text does not identify a choice.
 */
export function questionBankAnswerKeys(
  answer: string | null | undefined,
  options: Record<string, string>,
  mode: "single" | "multiple" | "explicit-multiple" | "infer",
  { submitted = false } = {},
): string[] {
  if (!answer?.trim()) return [];
  const needle = foldedAnswer(answer);
  const choices = Object.entries(options).map(([key, text]) => ({
    key,
    label: foldedAnswer(key),
    body: foldedAnswer(text),
  }));
  const labels = choices.filter(({ label }) => label === needle);
  if (labels.length) return labels.length === 1 ? [labels[0].key] : [];

  const keyForLabel = (part: string) => {
    const matches = choices.filter(({ label }) => label === part);
    return matches.length === 1 ? matches[0].key : undefined;
  };
  // Match the grader's comma-separated submission format for multi-select answers.
  if (submitted && mode !== "single" && needle.includes(",")) {
    const selected = needle.split(",").map(part => keyForLabel(part.trim()));
    if (selected.every(key => key !== undefined)) return [...new Set(selected)];
  }

  let sequence: string[] = [];
  if (mode !== "single") {
    const delimited = needle.split(/[,;，、；\s]+/);
    const parts = delimited.length === 1 ? [...needle] : delimited;
    // A repeated label is not a sequence. It may be a literal legacy option body.
    if (parts.length > 1 && parts.length <= choices.length && new Set(parts).size === parts.length) {
      const keys = parts.map(keyForLabel);
      if (keys.every(key => key !== undefined)) sequence = keys;
    }
  }
  if (mode === "explicit-multiple" && sequence.length) return sequence;

  const text = choices.filter(({ body }) => body === needle);
  const prefix = needle.match(/^(?:\(([A-Z])\)|([A-Z])\s*[).:\-])\s*(.*)$/);
  if (prefix) {
    const [, parenLabel, label, body] = prefix;
    const matches = choices.filter(choice => choice.label === (parenLabel || label));
    if (matches.length === 1) {
      const choice = matches[0];
      if ((body && choice.body === body) || (!body && text.every(match => match.key === choice.key))) {
        return [choice.key];
      }
    }
  }
  if (text.length) return text.length === 1 ? [text[0].key] : [];

  return sequence.length > 1 ? sequence : [];
}

export function isLegacyMultiChoice(entry: {
  question_type: string;
  correct_answer: string;
  options: Record<string, string>;
}): boolean {
  return entry.question_type === "choice" &&
    questionBankAnswerKeys(entry.correct_answer, entry.options, "infer").length > 1;
}
