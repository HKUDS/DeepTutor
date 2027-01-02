import { apiFetch, apiUrl } from '@/lib/api'
import { applySavedChatWorkspace } from '@/lib/chat-workspaces-cache'
import { invalidateClientCache, withClientCache } from '@/lib/client-cache'
import { recoveryPrincipal } from '@/lib/recovery-principal'
import { notifySessionsChanged } from '@/lib/session-events'
import type { ChatWorkspaceRegistration, WorkspaceChatDefaults, WorkspaceResources } from '@/lib/workspace-types'

export type { ChatWorkspaceRegistration, WorkspaceChatDefaults, WorkspaceResources }

export const inheritedWorkspaceResources = (): WorkspaceResources => ({
  skills: null,
  mcp: null,
  knowledge_bases: null,
})

export interface WorkspaceResourceOption {
  id: string
  name: string
  description?: string
  source?: string
  provenance_label?: string
  workspace_id?: string
  assigned?: boolean
  available?: boolean
}
export type WorkspaceResourceCatalog = Record<keyof WorkspaceResources, WorkspaceResourceOption[]>

export function getWorkspaceResources(workspaceId = ''): Promise<WorkspaceResourceCatalog> {
  return request(
    `/api/settings/workspace/resources?workspace_id=${encodeURIComponent(workspaceId)}`
  )
}

const endpoint = '/api/settings/workspace/registrations'

export interface ServerFolder {
  name: string
  path: string
}

export interface ServerFolderListing extends ServerFolder {
  roots: ServerFolder[]
  parent: string | null
  folders: ServerFolder[]
  truncated: boolean
}

export function browseServerFolders(path = ''): Promise<ServerFolderListing> {
  return request(`/api/settings/workspace/folders?path=${encodeURIComponent(path)}`)
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(apiUrl(url), init)
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail || `Request failed (${response.status})`)
  return payload as T
}

export function listWorkspaces(force = false): Promise<ChatWorkspaceRegistration[]> {
  return withClientCache(
    'workspaces:list',
    async () => {
      const result = await request<{ workspaces: ChatWorkspaceRegistration[] }>(endpoint)
      return result.workspaces
    },
    { force, ttlMs: 15_000 }
  )
}

export async function saveWorkspace(
  input: { name?: string; path?: string; archived?: boolean; resources?: WorkspaceResources; instructions?: string; chat_defaults?: WorkspaceChatDefaults },
  workspaceId?: string
): Promise<ChatWorkspaceRegistration> {
  const owner = recoveryPrincipal()
  const result = await request<{ workspace: ChatWorkspaceRegistration }>(
    workspaceId ? `${endpoint}/${encodeURIComponent(workspaceId)}` : endpoint,
    {
      method: workspaceId ? 'PATCH' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }
  )
  invalidateClientCache('workspaces:')
  invalidateClientCache('knowledge:')
  if (owner === recoveryPrincipal()) applySavedChatWorkspace(owner, result.workspace)
  notifySessionsChanged()
  return result.workspace
}

export interface WorkspaceRemovalPreview {
  display_name: string
  path: string
  conversations: number
  files: number
}

export function previewWorkspaceRemoval(workspaceId: string): Promise<WorkspaceRemovalPreview> {
  return request(`${endpoint}/${encodeURIComponent(workspaceId)}/removal-preview`)
}

export async function removeWorkspace(workspaceId: string, preview: WorkspaceRemovalPreview) {
  await request(`${endpoint}/${encodeURIComponent(workspaceId)}/remove`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(preview),
  })
  invalidateClientCache('workspaces:')
  invalidateClientCache('knowledge:')
  notifySessionsChanged()
}

export function workspaceChatHref(workspaceId: string): string {
  return `/chat?dt_workspace=${encodeURIComponent(workspaceId)}`
}

export interface WorkspaceCapabilities {
  manage_storage: boolean
  manage_files: boolean
  manage_resources: boolean
  manage_workspaces: boolean
}

export interface WorkspaceCatalog {
  root: string
  workspaces: ChatWorkspaceRegistration[]
  capabilities?: WorkspaceCapabilities
  migration?: { id: string } | null
}

export interface SystemWorkspaceSnapshot {
  generated_at: string
  models: Record<
    string,
    {
      active_profile_id?: string
      active_model_id?: string
      profiles: {
        id?: string
        name?: string
        binding?: string
        endpoint_origin?: string
        models: { id?: string; name?: string; model?: string }[]
      }[]
    }
  >
  mcp: { name: string; enabled: boolean; transport: string; endpoint_origin: string }[]
}

export function getWorkspaceCatalog(): Promise<WorkspaceCatalog> {
  return request<WorkspaceCatalog>(endpoint)
}

export async function migrateWorkspace(
  path: string,
  workspaceId?: string
): Promise<WorkspaceCatalog> {
  const result = await request<WorkspaceCatalog>(
    workspaceId
      ? `${endpoint}/${encodeURIComponent(workspaceId)}/migrate`
      : `${endpoint}/migrate-root`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    }
  )
  invalidateClientCache('workspaces:')
  invalidateClientCache('knowledge:')
  notifySessionsChanged()
  return result
}

export function getSystemWorkspaceSnapshot(): Promise<SystemWorkspaceSnapshot> {
  return request<SystemWorkspaceSnapshot>(`${endpoint}/system-snapshot`, { method: 'POST' })
}

export function workspaceLabel(
  row: ChatWorkspaceRegistration,
  _zh: boolean,
  translate: (key: string) => string = key => key,
): string {
  if (row.kind === 'system') return translate('System workspace')
  if (row.kind === 'general') return translate('General workspace')
  return row.display_name
}

export async function resourceUsage(
  kind: keyof WorkspaceResources,
  resourceId: string,
  skillWorkspace = ''
): Promise<string[]> {
  const params = new URLSearchParams({
    kind,
    resource_id: resourceId,
    skill_workspace: skillWorkspace,
  })
  const result = await request<{ workspaces: { display_name: string }[] }>(
    `/api/settings/workspace/resource-usage?${params}`
  )
  return result.workspaces.map(row => row.display_name)
}

export interface KnowledgeMovePreview {
  source_id: string
  target_id: string
  source_workspace_id: string
  target_workspace_id: string
  name: string
  files: number
  bytes: number
  assignments: { workspace_id: string; display_name: string }[]
  blockers: string[]
  status?: string
  cleanup_path?: string
}

export function previewKnowledgeMove(sourceId: string, targetWorkspaceId: string): Promise<KnowledgeMovePreview> {
  return request('/api/settings/workspace/knowledge-bases/preview-move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_id: sourceId, target_workspace_id: targetWorkspaceId }),
  })
}

export async function moveKnowledgeBase(sourceId: string, targetWorkspaceId: string): Promise<KnowledgeMovePreview> {
  const result = await request<KnowledgeMovePreview>('/api/settings/workspace/knowledge-bases/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_id: sourceId, target_workspace_id: targetWorkspaceId }),
  })
  invalidateClientCache('workspaces:')
  invalidateClientCache('knowledge:')
  notifySessionsChanged()
  return result
}
