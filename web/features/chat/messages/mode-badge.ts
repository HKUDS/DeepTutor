const MODE_BADGE_LABELS: Record<string, string> = {
  chat: 'Chat',
  ask_questions: 'Ask Questions',
  deep_solve: 'Solve',
  deep_question: 'Quiz',
  deep_research: 'Research',
  math_animator: 'Math Animator',
  video_lesson: 'Video Lesson',
  audio_overview: 'Audio Overview',
  visualize: 'Visualize',
  mastery_path: 'Mastery Path',
  immersive_reading: 'Immersive Reading',
}

/**
 * Returns the i18n key (and a sensible fallback) for the capability badge
 * shown above a user's message. Callers must run `t(...)` on the result.
 *
 * Kept out of `ChatMessageList.tsx` so the turn navigator can label a turn
 * without pulling the markdown/transcript stack into the empty chat route.
 */
export function getModeBadgeLabel(capability?: string | null): string {
  if (!capability) return MODE_BADGE_LABELS.chat
  const known = MODE_BADGE_LABELS[capability]
  if (known) return known
  return capability
    .split('_')
    .filter(Boolean)
    .map(word => word[0].toUpperCase() + word.slice(1))
    .join(' ')
}
