'use client'

import { useLearningIndex } from '@/hooks/useLearningIndex'
import { allLearningActivity } from '@/lib/learning-dashboard'
import { FocusResumeCards } from './FocusResumeCards'
import { learningToResume } from './resume'
import { useDueReviews } from './useDueReviews'

/** Under an empty chat: the way back into what the learner is in the middle of. */
export function FocusChatResume() {
  const { sources, loading } = useLearningIndex()
  const practice = useDueReviews()
  // The learning row stands first. Showing the review alone would slide it down
  // a row, under a click already on its way, once the index arrives.
  if (loading) return null
  return (
    <FocusResumeCards compact resume={learningToResume(allLearningActivity(sources))} practice={practice} />
  )
}
