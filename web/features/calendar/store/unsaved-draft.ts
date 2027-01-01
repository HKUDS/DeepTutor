import { RECOVERY_PRINCIPAL_CHANGED, recoveryPrincipal } from '@/lib/recovery-principal'
import type { Anchor } from '../components/AnchoredPopover'
import type { EventDraft } from '../model/draft'
import type { EventItem } from '../model/items'
import type { EditScope } from '../transport/api'

/** The event editor's changed, not yet saved content, and what it takes to reopen it. */
export interface UnsavedDraft {
  /** What the editor opened with; the draft counts as changed against this. */
  initial: EventDraft
  draft: EventDraft
  scope: EditScope
  original?: EventItem
  anchor: Anchor
  /** A save is in flight: still worth a warning, but not to be opened twice. */
  saving?: boolean
}

/**
 * Lives outside the page, so leaving the calendar by any route — a link, Back,
 * a shortcut, another workspace — keeps the draft for the next visit. It holds
 * something exactly while an editor has changes to lose; closing or reloading
 * the tab is the one exit it cannot survive, so the browser asks there.
 */
let unsaved: UnsavedDraft | null = null
let owner: string | null = null

const warn = (event: BeforeUnloadEvent) => {
  event.preventDefault()
  event.returnValue = ''
}

/** Another account never sees the draft; a pending or repeated sign-in keeps it. */
const checkOwner = () => {
  const account = recoveryPrincipal()
  if (account === null) return
  if (owner === null) owner = account
  else if (owner !== account) setUnsavedDraft(null)
}

export function unsavedDraft(): UnsavedDraft | null {
  return unsaved
}

export function setUnsavedDraft(next: UnsavedDraft | null): void {
  unsaved = next
  if (typeof window === 'undefined') return
  if (next) {
    owner = recoveryPrincipal() ?? owner
    window.addEventListener('beforeunload', warn)
    window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, checkOwner)
  } else {
    owner = null
    window.removeEventListener('beforeunload', warn)
    window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, checkOwner)
  }
}
