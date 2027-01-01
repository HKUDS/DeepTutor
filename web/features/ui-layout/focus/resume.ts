import type { LearningActivity } from '@/lib/learning-dashboard'

/**
 * The one thing to go on with: the learning touched last that is not finished.
 * Question sets are left out, since today's review already stands beside it.
 */
export function learningToResume(activity: readonly LearningActivity[]): LearningActivity | undefined {
  return activity.find(item => item.kind !== 'practice' && (item.progress ?? 0) < 1)
}
