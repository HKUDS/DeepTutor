/**
 * The proposal request in flight, for each account and workspace of this tab.
 *
 * The request outlives the page that sent it: leaving Books neither cancels
 * the socket nor stops the server. Its state therefore lives here rather than
 * in the form, or a form that is reopened would offer to send it again.
 *
 * It lives in memory only. After a reload, or in another tab, the request may
 * still be running on the server, and there is nothing here to tell that by.
 */
import { useSyncExternalStore } from 'react'
import { bookDraftScope } from '@/lib/book-draft'
import { RECOVERY_PRINCIPAL_CHANGED } from '@/lib/recovery-principal'

export interface BookCreation {
  /** The form that sent it; null for the new-book form. */
  origin: string | null
  running: boolean
  /**
   * Why it ended without a book, kept until the next attempt. After a
   * `BookSocketOutcomeUnknownError` the server may still produce one; nothing
   * is sent again, and nothing stays locked, on that account.
   */
  error?: unknown
}

const creations = new Map<string, BookCreation>()
const listeners = new Set<() => void>()

const keyOf = (scope: string | null) => scope ?? ''

function update(scope: string | null, creation: BookCreation | null) {
  if (creation) creations.set(keyOf(scope), creation)
  else creations.delete(keyOf(scope))
  listeners.forEach(listener => listener())
}

/** Sends a request, or returns null when this scope already has one running. */
export function startBookCreation<T>(
  scope: string | null,
  origin: string | null,
  send: () => Promise<T>
): Promise<T> | null {
  if (creations.get(keyOf(scope))?.running) return null
  update(scope, { origin, running: true })
  return (async () => {
    try {
      const result = await send()
      update(scope, null)
      return result
    } catch (error) {
      update(scope, { origin, running: false, error })
      throw error
    }
  })()
}

/** Forget a failure; a running request is not forgotten. */
export function dismissBookCreationFailure(scope: string | null): void {
  if (creations.get(keyOf(scope))?.running === false) update(scope, null)
}

function subscribe(onChange: () => void) {
  listeners.add(onChange)
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange)
  return () => {
    listeners.delete(onChange)
    window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange)
  }
}

export function useBookScope(): string | null {
  return useSyncExternalStore(subscribe, bookDraftScope, () => null)
}

/** The request of the current account and workspace, and of no other. */
export function useBookCreation(): BookCreation | null {
  return useSyncExternalStore(
    subscribe,
    () => creations.get(keyOf(bookDraftScope())) ?? null,
    () => null
  )
}

interface ShownForm {
  origin: string | null
  /** Empties the form once what it holds has become a book. */
  reset: () => void
}
let shownForm: ShownForm | null = null

/** Registers the form on screen, which need not be the one that sent the request. */
export function showBookForm(form: ShownForm): () => void {
  shownForm = form
  return () => {
    if (shownForm === form) shownForm = null
  }
}

export function shownBookForm(origin: string | null): ShownForm | null {
  return shownForm?.origin === origin ? shownForm : null
}
