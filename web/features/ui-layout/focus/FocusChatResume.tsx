'use client'

import { useLearningIndex } from '@/hooks/useLearningIndex'
import { allLearningActivity } from '@/lib/learning-dashboard'
import { FocusResumeCards } from './FocusResumeCards'
import { learningToResume } from './resume'
import { useDueReviews } from './useDueReviews'

/** Under an empty chat: the way back into what the learner is in the middle of. */
export function FocusChatResume() {
  const { sources } = useLearningIndex()
  const practice = useDueReviews()
  return (
    <FocusResumeCards compact resume={learningToResume(allLearningActivity(sources))} practice={practice} />
  )
}
