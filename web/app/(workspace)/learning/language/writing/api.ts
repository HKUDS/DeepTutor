import type {
  SchemaAttempt, SchemaCoWriterMaterialInput, SchemaDocumentSummaryResponse,
  SchemaDraftInput, SchemaMaterial, SchemaMaterialInput, SchemaWritingFeedback,
  SchemaSubmission, SchemaSubmissionInput, SchemaTask, SchemaTaskInput,
} from '@/contracts/generated/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { requestJson, requestVoid } from '@/shared/api/client'

export type WritingTask = SchemaTask & { automatic_title?: boolean | null }
export type WritingSubmission = SchemaSubmission & { note?: string }
export type RevisionChange = { kind: 'equal' | 'added' | 'removed'; text: string }
export type WritingMarkColor = 'yellow' | 'purple' | 'green'
export type WritingMark = {
  id: string
  start: number
  end: number
  draft_text: string
  quote: string
  color: WritingMarkColor
  addressed: boolean
}
export type WritingMarkUpdate = Partial<Pick<WritingMark, 'color' | 'addressed'>>

export function countDraftWords(text: string) {
  let words = 0
  for (const segment of new Intl.Segmenter(undefined, { granularity: 'word' }).segment(text)) {
    if (segment.isWordLike) words++
  }
  return words
}

export function writingTitle(task: WritingTask, draft: string, freeTitle: string) {
  if (!(task.automatic_title ?? (task.task_type === 'free' &&
    ['Free writing', '自由写作'].includes(task.title)))) return task.title
  const line = draft.trim().split(/[\r\n]/u)[0]
  const first = line.split(/(?<=[。！？])|(?<=[.!?])\s+/u, 1)[0].replace(/\s+/gu, ' ')
  const characters = Array.from(first)
  return first ? characters.slice(0, 48).join('').trimEnd() + (characters.length > 48 ? '…' : '') : freeTitle
}

export type StoredDraftReview = {
  id: string
  attempt_id: string
  created_at: string
  text: string
  draft_version: number
  annotations: SchemaWritingFeedback['annotations']
  ignored_annotations?: readonly number[]
}

export type WritingGuidanceMode = 'plan' | 'hint' | 'paragraph' | 'evaluation' | 'patterns'
export type PatternSource = 'selection' | 'paragraph'
export type SentencePattern = { label: string; template: string; explanation: string }
export type WritingGuidance = {
  id: string
  attempt_id: string
  created_at: string
  mode: WritingGuidanceMode
  message: string
  draft_version: number
  draft_text: string
  selection: string
  selection_start: number | null
  pattern_source?: PatternSource | null
  patterns?: SentencePattern[]
  strengths?: { label: string; quote: string; explanation: string }[]
  suggestions?: { advice: string; quote: string; addressed?: boolean }[]
}
export type RequestGuidance = (id: string, data: {
  mode: WritingGuidanceMode; text: string; draft_version: number; selection: string; selection_start?: number
  pattern_source?: PatternSource
  previous_patterns?: string[]
}) => Promise<WritingGuidance>

export function writingApi(workspaceId: string) {
  function request<T>(path: string, method = 'GET', data?: unknown) {
    return requestJson<T>(scopedUrl('/api/language-learning' + path, workspaceId), {
      method,
      ...(data === undefined ? {} : {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      }),
    })
  }

  return {
    materials: () => request<SchemaMaterial[]>('/materials'),
    createMaterial: (data: SchemaMaterialInput) => request<SchemaMaterial>('/materials', 'POST', data),
    removeMaterial: (id: string) => requestVoid(
      scopedUrl(`/api/language-learning/materials/${id}`, workspaceId), { method: 'DELETE' },
    ),
    documents: async () => {
      const response = await requestJson<{ documents: SchemaDocumentSummaryResponse[] }>(
        scopedUrl('/api/documents', workspaceId),
        { cache: 'no-store' },
      )
      return response.documents
    },
    importCoWriter: (data: SchemaCoWriterMaterialInput) =>
      request<SchemaMaterial>('/materials/import/co-writer', 'POST', data),
    importDocx: (form: FormData) => requestJson<SchemaMaterial>(
      scopedUrl('/api/language-learning/materials/import/docx', workspaceId),
      { method: 'POST', body: form },
    ),
    tasks: () => request<WritingTask[]>('/writing/tasks'),
    createTask: (data: SchemaTaskInput) => request<WritingTask>('/writing/tasks', 'POST', data),
    renameTask: (id: string, title: string) => request<WritingTask>(`/writing/tasks/${id}`, 'PATCH', { title }),
    setTaskMaterial: (id: string, materialId: string | null) =>
      request<WritingTask>(`/writing/tasks/${id}/material`, 'PUT', { material_id: materialId }),
    openAttempt: (task: string) => request<SchemaAttempt>(`/writing/tasks/${task}/attempts`, 'POST'),
    saveDraft: (id: string, data: SchemaDraftInput & { word_count: number }) =>
      request<SchemaAttempt>(`/writing/attempts/${id}/draft`, 'PUT', data),
    guidance: (id: string, data: Parameters<RequestGuidance>[1]) =>
      request<WritingGuidance>(
        `/writing/attempts/${id}/guidance`, 'POST', data),
    guidanceHistory: (id: string) => request<WritingGuidance[]>(`/writing/attempts/${id}/guidance`),
    marks: (id: string) => request<WritingMark[]>(`/writing/attempts/${id}/marks`),
    createMark: (id: string, data: Pick<WritingMark, 'id' | 'color' | 'start' | 'end'> & { draft_version: number }) =>
      request<WritingMark>(`/writing/attempts/${id}/marks`, 'POST', data),
    updateMark: (id: string, markId: string, data: WritingMarkUpdate) =>
      request<WritingMark>(`/writing/attempts/${id}/marks/${markId}`, 'PATCH', data),
    removeMark: (id: string, markId: string) => requestVoid(
      scopedUrl(`/api/language-learning/writing/attempts/${id}/marks/${markId}`, workspaceId), { method: 'DELETE' },
    ),
    setSuggestionAddressed: (attemptId: string, guidanceId: string, index: number, addressed: boolean) =>
      request<WritingGuidance>(`/writing/attempts/${attemptId}/guidance/${guidanceId}/suggestions/${index}`, 'PUT', { addressed }),
    reviewDraft: (id: string, data: { text: string; draft_version: number }) =>
      request<StoredDraftReview>(
        `/writing/attempts/${id}/review`, 'POST', data),
    reviews: (id: string) => request<StoredDraftReview[]>(`/writing/attempts/${id}/reviews`),
    ignoreReviewAnnotation: (attemptId: string, reviewId: string, index: number) =>
      request<StoredDraftReview>(`/writing/attempts/${attemptId}/reviews/${reviewId}/ignored/${index}`, 'PUT'),
    submissions: (id: string) => request<WritingSubmission[]>(`/writing/attempts/${id}/submissions`),
    submit: (id: string, data: SchemaSubmissionInput & { note: string }) =>
      request<WritingSubmission>(`/writing/attempts/${id}/submissions`, 'POST', data),
    compareSubmission: (id: string) => request<RevisionChange[]>(`/writing/submissions/${id}/comparison`),
    feedback: (submissionId: string, refresh = false) =>
      request<SchemaWritingFeedback>(
        `/writing/submissions/${submissionId}/feedback${refresh ? '?refresh=true' : ''}`,
        'POST',
      ),
  }
}
