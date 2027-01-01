import type { components } from '@/contracts/generated/api'
import { feedbackProblem, type FiledIssue } from '@/lib/feedback-api'
import { skillsApiUrl } from '@/lib/skills-api'
import { requestJson } from '@/shared/api/client'

export type SkillShareReview = components['schemas']['ShareReview']
export type SkillCard = components['schemas']['ShareCard']
export type SkillCardSuggestion = components['schemas']['ShareSuggestion']

export const SKILL_TRACKS = ['academics', 'skills-interests', 'educators', 'companions'] as const

/** Interface languages in which EduHub shows a summary of its own, besides English. */
const SUMMARY_LANGUAGES = ['es', 'fr', 'ja', 'pl', 'pt', 'ru', 'zh', 'zh-tw']
export const summaryLanguage = (language: string) =>
  SUMMARY_LANGUAGES.includes(language.toLowerCase()) ? language.toLowerCase() : ''

const url = (name: string, action = '') =>
  skillsApiUrl(`/api/skills/${encodeURIComponent(name)}/share${action}`)
const post = <T>(path: string, body: unknown) =>
  requestJson<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

export const skillShare = {
  review: (name: string) => requestJson<SkillShareReview>(url(name)),
  suggest: (name: string, language: string) =>
    post<SkillCardSuggestion>(url(name, '/suggest'), { language }),
  send: (name: string, card: SkillCard) => post<FiledIssue>(url(name), card),
}

const PROBLEMS = [
  'github_unreachable',
  'github_refused',
  'summary_english',
  'skill_incomplete',
  'skill_keys',
  'skill_too_large',
  'skill_not_yours',
]
export const skillShareProblem = (code: string) =>
  PROBLEMS.includes(code) ? `eduhub.share.problems.${code}` : feedbackProblem(code)
