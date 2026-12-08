import type {
  SchemaAttempt, SchemaCoWriterMaterialInput, SchemaDocumentSummaryResponse,
  SchemaDraftInput, SchemaMaterial, SchemaMaterialInput, SchemaWritingFeedback,
  SchemaSubmission, SchemaSubmissionInput, SchemaTask, SchemaTaskInput,
} from '@/contracts/generated/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { requestJson } from '@/shared/api/client'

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
    tasks: () => request<SchemaTask[]>('/writing/tasks'),
    createTask: (data: SchemaTaskInput) => request<SchemaTask>('/writing/tasks', 'POST', data),
    openAttempt: (task: string) => request<SchemaAttempt>(`/writing/tasks/${task}/attempts`, 'POST'),
    saveDraft: (id: string, data: SchemaDraftInput) =>
      request<SchemaAttempt>(`/writing/attempts/${id}/draft`, 'PUT', data),
    submissions: (id: string) => request<SchemaSubmission[]>(`/writing/attempts/${id}/submissions`),
    submit: (id: string, data: SchemaSubmissionInput) =>
      request<SchemaSubmission>(`/writing/attempts/${id}/submissions`, 'POST', data),
    feedback: (submissionId: string, refresh = false) =>
      request<SchemaWritingFeedback>(
        `/writing/submissions/${submissionId}/feedback${refresh ? '?refresh=true' : ''}`,
        'POST',
      ),
  }
}
