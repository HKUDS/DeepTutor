import { recoveryPrincipal } from './recovery-principal'
import { browserStorage } from '@/shared/storage'

/**
 * The content workspace this tab is in.
 *
 * A URL that names a workspace (`dt_workspace`, including the empty value for
 * General) selects it; a URL that names none stays where the tab already is.
 * Links therefore never need to carry the scope to stay put, and leaving a
 * workspace is always an explicit act. A fresh tab resumes the last workspace
 * used by this account. An unresolved identity never reads shared browser state.
 */
function storageKey(owner: string): string {
  return owner === 'single-user' ? 'deeptutor:workspace' : `deeptutor:workspace:${owner}`
}

let remembered: { owner: string | null; id: string } | null = null

function storedWorkspaceId(): string {
  const owner = recoveryPrincipal()
  if (remembered?.owner === owner) return remembered.id
  if (!owner) return ''
  const key = storageKey(owner)
  return browserStorage.readRaw('session', key) ?? browserStorage.readRaw('local', key) ?? ''
}

/** Only persist a selection after checking the account's catalog. */
export function rememberWorkspaceId(workspaceId: string): void {
  const owner = recoveryPrincipal()
  remembered = { owner, id: workspaceId }
  if (!owner) return
  const key = storageKey(owner)
  browserStorage.writeRaw('session', key, workspaceId)
  browserStorage.writeRaw('local', key, workspaceId)
}

/** The workspace a URL names explicitly, or null when it names none. */
export function workspaceIdOf(search: URLSearchParams): string | null {
  return search.get('dt_workspace') ?? search.get('workspace')
}

export function activeWorkspaceId(): string {
  if (typeof window === 'undefined') return ''
  const named = workspaceIdOf(new URLSearchParams(window.location.search))
  if (named !== null) {
    remembered = { owner: recoveryPrincipal(), id: named }
    return named
  }
  return storedWorkspaceId()
}

export function scopedUrl(path: string, workspaceId = activeWorkspaceId()): string {
  // Never attach local identity to third-party URLs (including signed media).
  const origin = typeof window === 'undefined' ? 'http://workspace.local' : window.location.origin
  if (path.startsWith('//')) return path
  const absolute = /^https?:\/\//.test(path)
  if (!path.startsWith('/') && !absolute) return path
  const url = new URL(path, origin)
  if (url.origin !== origin) return path
  if (!url.searchParams.has('dt_workspace'))
    url.searchParams.set('dt_workspace', url.searchParams.get('workspace') ?? workspaceId)
  return absolute ? url.toString() : `${url.pathname}${url.search}${url.hash}`
}

let navigate: ((path: string) => void) | undefined
let replaceRoute: ((path: string) => void) | undefined
let navigationVersion = 0

/** Installed by the root navigation bridge; callers need no router singleton. */
export function registerWorkspaceNavigator(push: (path: string) => void, replace = push): () => void {
  navigate = push
  replaceRoute = replace
  return () => {
    if (navigate === push) {
      navigate = undefined
      replaceRoute = undefined
    }
  }
}

/** An archived selection must not be restored by Back or by a fresh tab. */
export function onWorkspaceArchived(workspaceId: string): void {
  if (!workspaceId || activeWorkspaceId() !== workspaceId) return
  ++navigationVersion
  rememberWorkspaceId('')
  const url = new URL(window.location.href)
  url.searchParams.delete('workspace')
  url.searchParams.set('dt_workspace', '')
  replaceRoute?.(`${url.pathname}${url.search}${url.hash}`)
}

export async function selectWorkspace(
  workspaceId: string,
  destination = '/learning',
  options?: { beforeNavigate?: () => Promise<void> }
): Promise<void> {
  const owner = recoveryPrincipal()
  const version = ++navigationVersion
  const pending: Promise<void>[] = []
  window.dispatchEvent(new CustomEvent('deeptutor:before-workspace-switch', { detail: pending }))
  try {
    await Promise.all(pending)
    if (version !== navigationVersion || owner !== recoveryPrincipal()) return
    await options?.beforeNavigate?.()
  } catch {
    const { notify } = await import('./notifications')
    const { default: i18n } = await import('i18next')
    notify(i18n.t('Could not save the draft. Free browser storage before switching workspaces.'), { tone: 'error' })
    window.dispatchEvent(new CustomEvent('deeptutor:workspace-switch-error'))
    return
  }
  if (version !== navigationVersion || owner !== recoveryPrincipal()) return
  // Next owns navigation. The workspace layout resets only scoped runtimes;
  // the document, account settings and loaded assets stay in place.
  const url = new URL(scopedUrl(destination, workspaceId), window.location.origin)
  navigate?.(`${url.pathname}${url.search}${url.hash}`)
}

/** Keep live runtimes when staying in one store; reset them before crossing stores. */
export function navigateTask(path: string, push: (path: string) => void): void {
  const url = new URL(path, window.location.origin)
  const target = workspaceIdOf(url.searchParams)
  if (target === null || target === activeWorkspaceId()) push(scopedUrl(path))
  else void selectWorkspace(target, path)
}
