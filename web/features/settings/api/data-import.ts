import { apiFetch, apiUrl, redirectToLogin } from '@/lib/api'

export const MAX_IMPORT_BYTES = 1024 ** 3

export type ImportBlocker = {
  code: string
  message: string
  conversations: string[]
  /** The store a `newer_schema` blocker is about. */
  store?: string
}
export type ImportWarning = { code: string; message: string }

export type ImportPreview = {
  preview_id: string
  expires_at: string
  manifest_version: number
  app_version: string | null
  session_backend: string
  conversation_count: number
  message_count: number
  attachment_count: number
  file_count: number
  bytes: number
  not_imported: string[]
  blockers: ImportBlocker[]
  warnings: ImportWarning[]
}

export type ImportResult = {
  operation_id: string
  workspace_id: string
  workspace_name: string
  conversation_count: number
  attachment_count: number
  file_count: number
}

const endpoint = '/api/settings/workspace/data/import'

function failure(body: unknown, status: number): Error {
  const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : undefined
  return new Error(typeof detail === 'string' ? detail : `Request failed (${status})`)
}

function parse(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

/** Upload a ZIP for validation; fetch cannot report upload progress, XHR can. */
export function uploadImportPreview(
  file: File,
  onProgress: (fraction: number) => void
): Promise<ImportPreview> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', apiUrl(`${endpoint}/preview`))
    xhr.withCredentials = true
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      // Like apiFetch: an expired login leaves the page; the promise stays pending.
      if (redirectToLogin(xhr.status)) return
      const body = parse(xhr.responseText)
      if (xhr.status >= 200 && xhr.status < 300 && body) resolve(body as ImportPreview)
      else reject(failure(body, xhr.status))
    }
    xhr.onerror = () => reject(new Error('Unable to reach the server'))
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  })
}

export async function confirmImport(
  previewId: string,
  workspaceName: string
): Promise<ImportResult> {
  const response = await apiFetch(apiUrl(endpoint), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preview_id: previewId, workspace_name: workspaceName }),
  })
  const body = parse(await response.text())
  if (!response.ok || !body) throw failure(body, response.status)
  return body as ImportResult
}
