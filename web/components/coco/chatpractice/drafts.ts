import type { DraftQuestion, ImportBody, PhotoRef } from "./api";

/** A drafted question as the parent edits it before importing. */
export interface EditableQuestion extends Omit<DraftQuestion, "photos"> {
  /** The photos chosen to show with the question (AI's suggestion at first). */
  photos: PhotoRef[];
  /** Every photo she sent in that conversation, to choose from (原题 only). */
  allPhotos: PhotoRef[];
  key: string;
  sessionId: string;
  /** Title of the conversation it came from. */
  source: string;
  include: boolean;
  /** Also put it in 错题 so the bank schedules a review tomorrow. */
  review: boolean;
}

/**
 * Every question starts included. Problems she did not solve on her own go
 * to 错题 review by default; 同类题 are fresh practice, so they do not.
 */
export function editable(
  draft: DraftQuestion,
  sessionId: string,
  source: string,
  photos: PhotoRef[] = [],
): EditableQuestion {
  return {
    ...draft,
    photos: draft.photos.flatMap(
      (n) => photos.find((p) => p.number === n && p.found) ?? [],
    ),
    allPhotos:
      draft.origin === "原题" ? photos.filter((photo) => photo.found) : [],
    key: `${sessionId}-${draft.group}-${draft.origin}`,
    sessionId,
    source,
    include: true,
    review: draft.origin === "原题" && draft.solved !== "自己做出来",
  };
}

export function importPayload(
  day: string,
  rows: EditableQuestion[],
): ImportBody {
  const chosen = rows.filter((row) => row.include);
  return {
    day,
    sessions: [...new Set(chosen.map((row) => row.sessionId))],
    questions: chosen.map((row) => ({
      question: row.question.trim(),
      answer: row.answer.trim(),
      explanation: row.explanation.trim(),
      kind: row.kind,
      options: row.kind === "单选" ? row.options : [],
      review: row.review,
      source: row.source,
      photos: row.photos.map(({ session_id, attachment_id, filename }) => ({
        session_id,
        attachment_id,
        filename,
      })),
    })),
  };
}

const NUMBER = /\d+(?:\.\d+)?/g;

/**
 * What a 同类题 changed, so it is not mistaken for the same question:
 * 「换了数字：21→25，19→17」, matching numbers in order of appearance.
 */
export function numberChanges(original: string, variant: string): string {
  const before = original.match(NUMBER) ?? [];
  const after = variant.match(NUMBER) ?? [];
  if (before.length !== after.length) return "换了数字或说法";
  const changed = before
    .map((n, i) => (n === after[i] ? null : `${n}→${after[i]}`))
    .filter(Boolean);
  return changed.length
    ? `换了数字：${changed.join("，")}`
    : "数字没变，换了说法";
}

/** Choose or drop one photo; the chosen ones stay in the order she sent them. */
export function togglePhoto(
  row: EditableQuestion,
  photo: PhotoRef,
): EditableQuestion {
  const chosen = row.photos.some((p) => p.number === photo.number);
  const photos = chosen
    ? row.photos.filter((p) => p.number !== photo.number)
    : [...row.photos, photo].sort((a, b) => a.number - b.number);
  return { ...row, photos };
}
