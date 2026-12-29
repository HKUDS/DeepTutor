/**
 * Unsubmitted book input, kept in this browser until it is submitted.
 *
 * Scoped to the signed-in account and the workspace, so a shared browser never
 * offers one person's draft to another. Nothing is stored before the account
 * is known.
 */
import { BOOKS_HOME } from '@/lib/learning-routes'
import type { BookDepth, BookProposal } from '@/lib/book-types'
import type { SourceCandidate } from '@/hooks/useTopicSourceLibrary'
import { recoveryPrincipal } from '@/lib/recovery-principal'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import { browserStorage, dynamicStorageKey, type StorageKey } from '@/shared/storage'

export interface BookDraft {
  intent: string
  language: string
  depth: BookDepth
  /**
   * Whole rows rather than keys: a file inside a library, or a question found
   * by search, is not in the listing when the form reopens, and a bare key
   * would be dropped from the request without a word.
   */
  sources: SourceCandidate[]
}

export const EMPTY_BOOK_DRAFT: BookDraft = {
  intent: '',
  language: 'auto',
  depth: 'standard',
  sources: [],
}

/** Edits to a proposal, with the proposal they were made against. */
interface ProposalDraft {
  base: string
  edited: BookProposal
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)

function isBookDraft(value: unknown): value is BookDraft {
  return (
    isRecord(value) &&
    typeof value.intent === 'string' &&
    typeof value.language === 'string' &&
    ['brief', 'standard', 'deep'].includes(value.depth as string) &&
    Array.isArray(value.sources) &&
    value.sources.every(row => isRecord(row) && typeof row.key === 'string')
  )
}

function isProposalDraft(value: unknown): value is ProposalDraft {
  return (
    isRecord(value) &&
    typeof value.base === 'string' &&
    isRecord(value.edited) &&
    typeof value.edited.title === 'string'
  )
}

/** Whose draft this is, or null while the account is still unknown. */
export function bookDraftScope(): string | null {
  const principal = recoveryPrincipal()
  return principal === null
    ? null
    : `${encodeURIComponent(principal)}:${encodeURIComponent(activeWorkspaceId())}`
}

const draftKey = (scope: string): StorageKey<BookDraft | null> =>
  dynamicStorageKey(
    {
      scope: 'local',
      version: 1,
      fallback: null,
      validate: (value): value is BookDraft | null => isBookDraft(value),
    },
    `book-draft:${scope}`
  )

const proposalKey = (scope: string, bookId: string): StorageKey<ProposalDraft | null> =>
  dynamicStorageKey(
    {
      scope: 'local',
      version: 1,
      fallback: null,
      validate: (value): value is ProposalDraft | null => isProposalDraft(value),
    },
    `book-proposal-draft:${scope}:${encodeURIComponent(bookId)}`
  )

export function isEmptyBookDraft(draft: BookDraft): boolean {
  return (
    !draft.intent.trim() &&
    !draft.sources.length &&
    draft.language === EMPTY_BOOK_DRAFT.language &&
    draft.depth === EMPTY_BOOK_DRAFT.depth
  )
}

export function readBookDraft(scope: string): BookDraft | null {
  return browserStorage.read(draftKey(scope))
}

/** False when the browser refused to keep it (storage full or blocked). */
export function writeBookDraft(scope: string, draft: BookDraft): boolean {
  return isEmptyBookDraft(draft)
    ? browserStorage.remove(draftKey(scope))
    : browserStorage.write(draftKey(scope), draft)
}

/** Drop the draft that became a book, but not one started since. */
export function clearSubmittedBookDraft(scope: string, intent: string): void {
  if (readBookDraft(scope)?.intent === intent) browserStorage.remove(draftKey(scope))
}

export function readProposalDraft(
  scope: string,
  bookId: string,
  proposal: BookProposal
): BookProposal | null {
  const saved = browserStorage.read(proposalKey(scope, bookId))
  return saved?.base === JSON.stringify(proposal) ? saved.edited : null
}

export function writeProposalDraft(
  scope: string,
  bookId: string,
  proposal: BookProposal,
  edited: BookProposal
): boolean {
  return browserStorage.write(proposalKey(scope, bookId), {
    base: JSON.stringify(proposal),
    edited,
  })
}

export function clearProposalDraft(scope: string, bookId: string): void {
  browserStorage.remove(proposalKey(scope, bookId))
}

/** The new-book form has its own URL, so Back leaves it for the library. */
export function newBookRoute(): string {
  return scopedUrl(`${BOOKS_HOME}?create=1`)
}
