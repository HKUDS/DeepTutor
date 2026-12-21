import { apiFetch } from '@/shared/api/client'
import { invalidateClientCache } from '@/lib/client-cache'
import { notifySessionsChanged } from '@/lib/session-events'

export type ProjectSummary = {
  id: string
  title: string
  created_at: number
  updated_at: number
  completed: number
  total: number
  archived: boolean
  content_workspace_id?: string
}
export type TopicProgress = {
  path_id: string
  name: string
  assessed: number
  total: number
  gaps: string[]
}
export type LearningProject = {
  id: string
  revision: number
  created_at: number
  updated_at: number
  prompt: string
  update: string
  title: string
  outcome: string
  subjects: { name: string; starting_point: string; role: string }[]
  milestones: Milestone[]
  attempts: { milestone_id: string; title: string; work: string; answer: string; passed: boolean; feedback: string; submitted_at: number }[]
  snapshot: { topics: TopicProgress[]; journal: string[]; tasks: string[]; unavailable: string[] }
  use_progress: boolean
  example: boolean
  archived: boolean
}
export type Milestone = {
  id: string
  title: string
  subjects: string[]
  connection: string
  task: string
  criteria: string
  question: string
  choices: string[]
}
type ProjectRequest = { prompt: string; use_progress: boolean; example: boolean }
type Replan = { revision: number; update: string; use_progress: boolean }
type Submission = { revision: number; work: string; answer: string }
type ArchiveProject = { revision: number; archived: boolean }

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
