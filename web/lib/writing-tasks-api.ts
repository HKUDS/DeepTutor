import type { SchemaTask, SchemaTaskInput } from '@/contracts/generated/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { requestJson, requestVoid } from '@/shared/api/client'

const tasksPath = '/api/language-learning/writing/tasks'

export function createWritingTask(workspaceId: string, data: SchemaTaskInput) {
  return requestJson<SchemaTask>(scopedUrl(tasksPath, workspaceId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export function removeWritingTask(workspaceId: string, id: string) {
  return requestVoid(scopedUrl(`${tasksPath}/${encodeURIComponent(id)}`, workspaceId), {
    method: 'DELETE',
  })
}
