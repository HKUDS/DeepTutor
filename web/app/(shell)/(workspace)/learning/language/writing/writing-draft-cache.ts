import type { SchemaAttempt } from '@/contracts/generated/api'
import { browserStorage } from '@/shared/storage'

const draftCacheKey = (id: string) => `deeptutor:writing-draft:${id}`

export type CachedDraft = { text: string; version: number }
export type WritingSaveState = 'idle' | 'saving' | 'failed' | 'conflict'

function parseDraft(raw: string | null): CachedDraft | undefined {
  try {
    const item = JSON.parse(raw ?? 'null')
    if (item && typeof item.text === 'string' && Number.isInteger(item.version)) return item
  } catch {
    // An unavailable or invalid cache does not prevent server saves.
  }
}

export function readCachedDraft(id: string): { draft: CachedDraft; fromSession: boolean } | undefined {
  const key = draftCacheKey(id)
  const session = parseDraft(browserStorage.readRaw('session', key))
  if (session) return { draft: session, fromSession: true }
  const local = parseDraft(browserStorage.readRaw('local', key))
  if (local) return { draft: local, fromSession: false }
}

/** Keep a per-tab copy and a durable recovery copy. A save only clears or
 * rebases its own copy so another tab's more recent edits remain recoverable. */
export function cacheDraft(attempt: SchemaAttempt, text: string, rebase = false) {
  const key = draftCacheKey(attempt.id)
  const previous = browserStorage.readRaw('session', key)
  const local = browserStorage.readRaw('local', key)
  if (text === attempt.draft_text) {
    browserStorage.removeRaw('session', key)
    if (previous === local || parseDraft(local)?.text === text) browserStorage.removeRaw('local', key)
    return
  }
  const value = JSON.stringify({ text, version: attempt.draft_version })
  browserStorage.writeRaw('session', key, value)
  if (!rebase || local === previous || local === null) browserStorage.writeRaw('local', key, value)
}
