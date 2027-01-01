import { afterEach, expect, it } from 'vitest'
import type { SchemaAttempt } from '@/contracts/generated/api'
import { browserStorage } from '@/shared/storage'
import { cacheDraft, readCachedDraft } from '@/app/(shell)/(workspace)/learning/language/writing/writing-draft-cache'

const id = 'writing-cache-test'
const key = `deeptutor:writing-draft:${id}`
const attempt = { id, draft_text: 'First', draft_version: 1 } as SchemaAttempt

afterEach(() => {
  browserStorage.removeRaw('session', key)
  browserStorage.removeRaw('local', key)
})

it('rebases edits made during a save and keeps a recoverable copy after a tab closes', () => {
  cacheDraft(attempt, 'First edit')
  cacheDraft(attempt, 'Latest edit')
  const saved = { ...attempt, draft_text: 'First edit', draft_version: 2 }
  cacheDraft(saved, 'Latest edit', true)
  expect(readCachedDraft(id)).toEqual({ draft: { text: 'Latest edit', version: 2 }, fromSession: true })
  browserStorage.removeRaw('session', key)
  expect(readCachedDraft(id)).toEqual({ draft: { text: 'Latest edit', version: 2 }, fromSession: false })
})

it('does not erase edits from another tab when a save completes', () => {
  cacheDraft(attempt, 'My edit')
  browserStorage.writeRaw('local', key, JSON.stringify({ text: 'Other tab edit', version: 1 }))
  cacheDraft({ ...attempt, draft_text: 'My edit', draft_version: 2 }, 'My edit', true)
  expect(readCachedDraft(id)).toEqual({ draft: { text: 'Other tab edit', version: 1 }, fromSession: false })
})
