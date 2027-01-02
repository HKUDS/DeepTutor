import type { NotebookEntry } from '@/lib/notebook-api'
import { questionBankAnswerKeys } from '@/lib/question-bank-answers'
import {
  isChoiceQuizQuestion,
  isConceptQuizQuestion,
  isFillInBlankQuizQuestion,
} from '@/lib/quiz-question-type'

/** Normalize for the controls only. A content edit must not reclassify a generated question. */
export function editorType(entry?: NotebookEntry) {
  if (!entry) return 'short_answer'
  const type = entry.question_type
  if (type === 'multi_choice' || type === 'multiple_select') return 'multi_choice'
  const keys = Object.keys(entry.options || {})
  if (isConceptQuizQuestion(type) && keys.every(key => key === 'T' || key === 'F'))
    return 'true_false'
  if (keys.length && questionBankAnswerKeys(entry.correct_answer, entry.options, 'infer').length > 1)
    return 'multi_choice'
  if (keys.length || type === 'single_choice' || isChoiceQuizQuestion(type)) return 'single_choice'
  if (type === 'fill_blank' || isFillInBlankQuizQuestion(type)) return 'fill_blank'
  if (type === 'coding' || type === 'written') return type
  return 'short_answer'
}
