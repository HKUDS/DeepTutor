import { apiFetch } from '@/shared/api/client'
import { invalidateClientCache } from '@/lib/client-cache'
import { notifySessionsChanged } from '@/lib/session-events'

import type {
  SchemaArchiveProject as ArchiveProject,
  SchemaLearningProject as LearningProject,
  SchemaMilestone as Milestone,
  SchemaProjectRequest as ProjectRequest,
  SchemaProjectSummary as ProjectSummary,
  SchemaReplan as Replan,
  SchemaSubmission as Submission,
} from '@/contracts/generated/api'

export type { LearningProject, Milestone, ProjectSummary }

export class ProjectError extends Error {
  constructor(readonly status: number) {
    super(`Project request failed (${status})`)
  }
}

const endpoint = '/api/learning-projects'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // apiFetch pins the active content workspace, including the default workspace.
  const response = await apiFetch(endpoint + path, { cache: 'no-store', ...init })
  if (!response.ok) throw new ProjectError(response.status)
  const result: T = await response.json()
  if (init?.method) {
    invalidateClientCache('navigation:learning-index')
    notifySessionsChanged()
  }
  return result
}

function save(path: string, body: object, method = 'POST') {
  return request<LearningProject>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const projectsApi = {
  list: (archived: boolean, signal: AbortSignal) =>
    request<ProjectSummary[]>(`?archived=${archived}`, { signal }),
  get: (id: string, signal: AbortSignal) =>
    request<LearningProject>(`/${encodeURIComponent(id)}`, { signal }),
  create: (body: ProjectRequest) => save('', body),
  replan: (id: string, body: Replan) => save(`/${encodeURIComponent(id)}/replan`, body),
  archive: (id: string, body: ArchiveProject) => save(`/${encodeURIComponent(id)}`, body, 'PATCH'),
  submit: (id: string, step: string, body: Submission) =>
    save(`/${encodeURIComponent(id)}/milestones/${encodeURIComponent(step)}/submit`, body),
}
