/** Product grouping only. Existing URLs and persisted records remain authoritative. */
import type { SessionSummary } from '@/lib/session-api'
import { isNoteSession, sessionRoute } from '@/lib/mastery-session'
export type NavigationCategory = 'home' | 'learning' | 'resources' | 'partners' | 'personalization'
/** Account-level places: the same in every workspace. */
export const PERSONALIZATION_ROOTS = [
  '/personalization',
  '/agents',
  '/space/personas',
  '/space/skills',
  '/space/html',
  '/space/mcp',
  '/space/cli-apps',
  '/memory',
] as const
const under = (pathname: string, root: string) => pathname === root || pathname.startsWith(`${root}/`)
export function categoryForPath(pathname: string): NavigationCategory {
  if (under(pathname, '/partners')) return 'partners'
  if (under(pathname, '/companion')) return 'partners'
  if (PERSONALIZATION_ROOTS.some(root => under(pathname, root))) return 'personalization'
  if (
    pathname === '/learning' ||
    pathname.startsWith('/learning/')
  )
    return 'learning'
  if (['/space', '/notebooks', '/knowledge-bases'].some(root => under(pathname, root)))
    return 'resources'
  return 'home'
}
export function isLearningSession(session: SessionSummary): boolean {
  return categoryForPath(sessionRoute(session).split('?')[0]) === 'learning'
}
export type SessionPlace = 'chat' | 'learning' | 'resources'
/**
 * The place a conversation belongs to. Nothing records which page started one,
 * so it follows what the conversation is attached to: a learning surface or a
 * note page. A linked task does not move it; it is still a chat.
 */
export function sessionPlace(session: SessionSummary): SessionPlace {
  if (isLearningSession(session)) return 'learning'
  if (isNoteSession(session)) return 'resources'
  return 'chat'
}
export function partnerSessionHref(session: {
  kind: 'partner' | 'group'
  owner_id: string
  session_key: string
}): string {
  const root = session.kind === 'group' ? '/partners/groups' : '/partners'
  return `${root}/${encodeURIComponent(session.owner_id)}?${new URLSearchParams({ session: session.session_key })}`
}

/** Query identities matter: practice items share a page but not a record. */
export function isNavigationTargetActive(
  href: string,
  pathname: string,
  search: URLSearchParams
): boolean {
  const target = new URL(href, 'http://localhost')
  const workspace = target.searchParams.get('dt_workspace') ?? target.searchParams.get('workspace')
  const currentWorkspace = search.get('dt_workspace') ?? search.get('workspace') ?? ''
  return (
    (pathname === target.pathname || pathname.startsWith(`${target.pathname}/`)) &&
    (workspace === null || workspace === currentWorkspace) &&
    [...target.searchParams].every(
      ([key, value]) => key === 'dt_workspace' || key === 'workspace' || search.get(key) === value
    )
  )
}
