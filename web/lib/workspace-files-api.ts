import { apiFetch, apiUrl, requestJson } from '@/lib/api'

/**
 * Client for the admin-only workspace file manager.
 *
 * The backend mounts these under `/api/settings/workspace` with the module
 * loader's `admin` policy, so a learner account gets 403 from every call and
 * never sees the panel. Workspace ids are passed explicitly: the same caller
 * can manage several registered workspaces, and the grant is per workspace.
 */

export interface WorkspaceFileEntry {
  path: string
  name: string
  kind: 'directory' | 'file'
  size_bytes: number | null
  modified_at: number
}

export interface WorkspaceFileListing {
  path: string
  entries: WorkspaceFileEntry[]
  truncated: boolean
}

export interface WorkspaceFileGrant {
  workspace_id: string
  granted: boolean
  granted_at: string | null
}

export interface WorkspaceTrashItem {
  /**
   * Identifies this delete operation inside the batch. A trashed folder keeps
   * its children inside one slot, so the slot is the restore unit.
   */
  slot: string
  name: string
  /** Workspace-relative path the entry was deleted from. */
  original: string
  kind: 'directory' | 'file'
  size_bytes: number | null
}

export interface WorkspaceTrashBatch {
  batch: string
  items: WorkspaceTrashItem[]
}

const base = '/api/settings/workspace/files'

function withWorkspace(workspaceId: string, params: Record<string, string> = {}): string {
  const search = new URLSearchParams(params)
  if (workspaceId) search.set('workspace_id', workspaceId)
  const query = search.toString()
  return query ? `${base}?${query}` : base
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const payload = await response.json()
    return String(payload?.detail ?? payload?.message ?? `Request failed (${response.status})`)
  } catch {
    return `Request failed (${response.status})`
  }
}

async function ensureOk(response: Response): Promise<void> {
  if (!response.ok) {
    throw new Error(await errorMessage(response))
  }
}

export async function listWorkspaceFiles(
  workspaceId: string,
  path = '.'
): Promise<WorkspaceFileListing> {
  const url = withWorkspace(workspaceId, { path })
  const response = await apiFetch(apiUrl(url))
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileListing
}

export async function getWorkspaceFileGrant(workspaceId: string): Promise<WorkspaceFileGrant> {
  return requestJson<WorkspaceFileGrant>(
    apiUrl(withWorkspace(workspaceId).replace('/files', '/files/grant')),
    { method: 'GET' }
  )
}

export async function grantWorkspaceFiles(workspaceId: string): Promise<WorkspaceFileGrant> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/grant')
  const response = await apiFetch(apiUrl(url), { method: 'POST' })
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileGrant
}

export async function revokeWorkspaceFiles(workspaceId: string): Promise<WorkspaceFileGrant> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/grant')
  const response = await apiFetch(apiUrl(url), { method: 'DELETE' })
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileGrant
}

export async function createWorkspaceFolder(
  workspaceId: string,
  path: string
): Promise<WorkspaceFileEntry> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/folders')
  const response = await apiFetch(apiUrl(url), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileEntry
}

export async function uploadWorkspaceFile(
  workspaceId: string,
  directory: string,
  file: File,
  overwrite = false
): Promise<WorkspaceFileEntry> {
  const form = new FormData()
  form.append('file', file)
  const url = withWorkspace(workspaceId, { path: directory, overwrite: String(overwrite) }).replace('/files', '/files/upload')
  const response = await apiFetch(apiUrl(url), { method: 'POST', body: form })
  if (response.status === 409) {
    throw new WorkspaceUploadConflictError(await errorMessage(response))
  }
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileEntry
}

export class WorkspaceUploadConflictError extends Error {}

export async function renameWorkspaceEntry(
  workspaceId: string,
  path: string,
  newName: string
): Promise<WorkspaceFileEntry> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/rename')
  const response = await apiFetch(apiUrl(url), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, new_name: newName }),
  })
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileEntry
}

export interface TrashResult {
  path: string
  trashed: boolean
  trash_path: string
  batch: string
}

export async function trashWorkspaceEntry(workspaceId: string, path: string): Promise<TrashResult> {
  const url = withWorkspace(workspaceId)
  const response = await apiFetch(apiUrl(url), {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  await ensureOk(response)
  return (await response.json()) as TrashResult
}

export async function listWorkspaceTrash(workspaceId: string): Promise<WorkspaceTrashBatch[]> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/trash')
  const response = await apiFetch(apiUrl(url))
  await ensureOk(response)
  const payload = (await response.json()) as { batches: WorkspaceTrashBatch[] }
  return payload.batches
}

export async function restoreWorkspaceEntry(
  workspaceId: string,
  batch: string,
  slot: string,
  destination = ''
): Promise<WorkspaceFileEntry> {
  const url = withWorkspace(workspaceId).replace('/files', '/files/restore')
  const response = await apiFetch(apiUrl(url), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ batch, slot, destination }),
  })
  await ensureOk(response)
  return (await response.json()) as WorkspaceFileEntry
}

export async function previewWorkspaceFile(
  workspaceId: string,
  path: string
): Promise<{ path: string; content: string; truncated: boolean }> {
  const url = withWorkspace(workspaceId, { path }).replace('/files', '/files/preview')
  const response = await apiFetch(apiUrl(url))
  await ensureOk(response)
  return (await response.json()) as { path: string; content: string; truncated: boolean }
}

export function formatFileSize(bytes: number | null | undefined): string {
  if (bytes == null) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[index]}`
}
