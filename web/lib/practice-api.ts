import { scopedUrl } from '@/lib/workspace-scope'
import { apiFetch, apiUrl } from '@/lib/api'
import type { NotebookEntry, NotebookEntryFilter } from '@/lib/notebook-api'

const ROOT = '/api/question-notebook/practice'
export type PracticeRating = 'again' | 'hard' | 'good' | 'easy'
export interface PracticeSummary {
  total: number
  mistakes: number
  due: number
  overdue: number
  reviewed_today: number
  next_due_at: number | null
  day_end: number
  timezone: string
}
export interface PracticeRef {
  id: number
  content_workspace_id?: string
  content_workspace_name?: string
}
export interface PracticeQuestion {
  content_workspace_id?: string
  content_workspace_name?: string
  entry: NotebookEntry
  state: { version: number; review_count: number; is_mistake: boolean; due_at: number | null }
}
export type PracticeMetric = 'questions' | 'mistakes' | 'reviews'
export type PracticeCounts = Record<PracticeMetric, number>
export interface PracticeAnalytics {
  timezone: string
  days: number
  start_date: string
  end_date: string
  updated_at: number
  daily: (PracticeCounts & { date: string })[]
  sources: (PracticeCounts & { source: string })[]
  totals: PracticeCounts
}
export const getPracticeAnalytics = (days = 30) =>
  request<PracticeAnalytics>(`/analytics?${params()}&days=${days}`)
export interface ImportPreview {
  token: string | null
  total: number
  valid: number
  exam?: boolean
  missing_answers?: number
  errors: { row: number; message: string }[]
  samples: { question: string; question_type: string; correct_answer: string; options?: Record<string, string>; tags: string[] }[]
}
export class PracticeRequestError extends Error {
  constructor(
    message: string,
    public status: number
  ) {
    super(message)
  }
}
async function request<T>(path: string, init?: RequestInit, workspaceId?: string): Promise<T> {
  const response = await apiFetch(
    apiUrl(workspaceId === undefined ? `${ROOT}${path}` : scopedUrl(`${ROOT}${path}`, workspaceId)),
    { cache: 'no-store', ...init }
  )
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new PracticeRequestError(
      typeof body.detail === 'string' ? body.detail : `Request failed: ${response.status}`,
      response.status
    )
  }
  return response.json() as Promise<T>
}
const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})
function params(): string {
  return new URLSearchParams({
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  }).toString()
}
export const getPracticeSummary = () =>
  request<PracticeSummary>(`/summary?${params()}`)
export const getPracticeQueue = () =>
  request<PracticeQuestion[]>(`/queue?${params()}`)
export const getMasteryPracticeQueue = (pathId: string, limit: number) => {
  const query = new URLSearchParams(params())
  query.set('mastery_path_id', pathId)
  query.set('limit', String(limit))
  return request<PracticeQuestion[]>(`/queue?${query}`)
}
export const getPracticeQuestion = (id: number, workspaceId?: string) =>
  request<PracticeQuestion>(`/questions/${id}`, undefined, workspaceId)
export interface BankQuestionInput {
  question: string
  question_type: string
  options: Record<string, string>
  correct_answer: string
  explanation: string
  difficulty: string
  tags: string[]
  updated_at?: number
}
export const createBankQuestion = (payload: BankQuestionInput) =>
  request<NotebookEntry>('/questions', json(payload))
export const updateBankQuestion = (id: number, payload: BankQuestionInput) =>
  request<NotebookEntry>(`/questions/${id}`, { ...json(payload), method: 'PUT' })
export const checkPracticeAnswer = (id: number, answer: string, workspaceId?: string, questionBank = false) =>
  request<{ correct: boolean | null }>(
    `/questions/${id}/check${questionBank ? '?question_bank=true' : ''}`,
    json({ answer }),
    workspaceId
  )
export interface PracticeFeedback {
  result: 'correct' | 'partial' | 'incorrect'
  feedback: string
  missing: string
}
export const getPracticeFeedback = (
  id: number, version: number, answer: string, workspaceId?: string, signal?: AbortSignal
) => request<PracticeFeedback>(
  `/questions/${id}/feedback`, { ...json({ version, answer }), signal }, workspaceId
)
export const savePracticeReview = (
  id: number,
  body: {
    request_id: string
    version: number
    rating: PracticeRating
    answer: string
    self_report?: boolean
  },
  workspaceId?: string,
  questionBank = false
) =>
  request<{ due_at: number; correct: boolean | null; rating: PracticeRating; is_mistake: boolean }>(
    `/questions/${id}/review${questionBank ? '?question_bank=true' : ''}`,
    json(body),
    workspaceId
  )
export function previewPracticeImport(file: File, target: 'bank' | 'mistakes' | 'restore') {
  const data = new FormData()
  data.append('file', file)
  data.append('target', target)
  // Stage only valid rows. The UI still requires explicit consent before a partial commit.
  data.append('skip_invalid', 'true')
  return request<ImportPreview>('/import/preview', { method: 'POST', body: data })
}
export const commitPracticeImport = (token: string) =>
  request<{ created: number; duplicates: number; skipped_invalid?: number }>('/import/commit', json({ token }))
export type BankExportFormat = 'csv' | 'xlsx' | 'json' | 'md' | 'anki'

export async function downloadBankExport(
  format: BankExportFormat,
  filter: NotebookEntryFilter & { entry_ids?: number[] }
) {
  const body = { ...filter, format, limit: undefined, offset: undefined }
  const response = await apiFetch(apiUrl(`${ROOT}/export`), json(body))
  return saveDownload(response, `question-bank.${format === 'anki' ? 'txt' : format}`)
}

export async function downloadPracticeTemplate(format: 'csv' | 'xlsx') {
  const response = await apiFetch(apiUrl(`${ROOT}/import/template?format=${format}`))
  return saveDownload(response, `practice-template.${format}`)
}

async function saveDownload(response: Response, filename: string) {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed: ${response.status}`)
  }
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export type DuplicateScope = Pick<
  NotebookEntryFilter,
  | 'category_id'
  | 'uncategorized'
  | 'mistakes_only'
  | 'bookmarked'
  | 'is_correct'
  | 'source'
  | 'material_id'
  | 'resolved'
  | 'score_trend'
  | 'search'
>
type CardSource = Pick<NotebookEntry, 'id' | 'source' | 'created_at'> & { title: string }
export type DuplicateGroup = Pick<
  NotebookEntry,
  'question' | 'question_type' | 'options' | 'correct_answer'
> & {
  token: string
  similarity?: number
  cards: (CardSource & {
    question?: string
    bookmarked: boolean
    attempts: number
    graded: number
    correct: number
    reviews: number
    due_at: number
    due: boolean
  })[]
}
export type ArchivedDuplicate = CardSource & { question: string; duplicate_archived_at: number }
export const previewDuplicates = (scope: DuplicateScope) =>
  request<DuplicateGroup[]>('/duplicates/preview', json(scope))
export const previewSimilar = (scope: DuplicateScope) =>
  request<DuplicateGroup[]>('/duplicates/preview?similar=true', json(scope))
export const archiveDuplicates = (
  scope: DuplicateScope,
  token: string,
  entry_ids: number[],
  keep_id?: number
) =>
  request<{ archived: number }>('/duplicates/archive', json({ scope, token, entry_ids, keep_id }))
export const archivedDuplicates = () => request<ArchivedDuplicate[]>('/duplicates/archived')
export const restoreDuplicate = ({ id, duplicate_archived_at }: ArchivedDuplicate) =>
  request<{ restored: number }>(
    '/duplicates/restore',
    json({ entry_id: id, duplicate_archived_at })
  )
