import type { NotebookEntry } from '@/lib/notebook-api'
import {
  isChoiceQuizQuestion,
  isConceptQuizQuestion,
  isFillInBlankQuizQuestion,
  resolveChoiceAnswerKey,
} from '@/lib/quiz-question-type'

/** Keep literal option text intact before interpreting delimiters in a multi-select key. */
export function choiceAnswerKeys(
  answer: string,
  options: Record<string, string>,
  multiple: boolean
): string[] {
  const keys = Object.keys(options)
  const resolve = (value: string) => {
    const match = resolveChoiceAnswerKey(value, options)
    return keys.find(key => key.toUpperCase() === match)
  }
  const one = resolve(answer)
  if (one) return [one]
  if (!multiple || !answer.trim()) return []
  let parts = answer.trim().split(/[,;，；\s]+/)
  if (parts.length === 1) parts = [...parts[0]]
  if (parts.length > keys.length) return []
  const matched = parts.map(resolve)
  return matched.every((key): key is string => key !== undefined) ? [...new Set(matched)] : []
}

/** Normalize for the controls only. A content edit must not reclassify a generated question. */
export function editorType(entry?: NotebookEntry) {
  if (!entry) return 'short_answer'
  const type = entry.question_type
  if (type === 'multi_choice' || type === 'multiple_select') return 'multi_choice'
  const keys = Object.keys(entry.options || {})
  if (isConceptQuizQuestion(type) && keys.every(key => key === 'T' || key === 'F'))
    return 'true_false'
  if (keys.length && choiceAnswerKeys(entry.correct_answer, entry.options, true).length > 1)
    return 'multi_choice'
  if (keys.length || type === 'single_choice' || isChoiceQuizQuestion(type)) return 'single_choice'
  if (type === 'fill_blank' || isFillInBlankQuizQuestion(type)) return 'fill_blank'
  if (type === 'coding' || type === 'written') return type
  return 'short_answer'
}
