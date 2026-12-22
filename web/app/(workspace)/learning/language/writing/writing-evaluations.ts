import type { WritingGuidance } from './api'

export function latestVersionEvaluation(
  entries: readonly WritingGuidance[], attemptId: string, draftVersion: number, text: string,
): WritingGuidance | undefined {
  return entries.filter(entry =>
    entry.mode === 'evaluation' && entry.attempt_id === attemptId &&
    entry.draft_version === draftVersion && entry.draft_text.trimEnd() === text.trimEnd(),
  ).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0]
}
