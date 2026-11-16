'use client'

import { Suspense, useEffect } from 'react'
import { useWorkspaceAccount } from '@/hooks/useWorkspaceAccount'
import { recoveryPrincipal } from '@/lib/recovery-principal'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { listWorkspaces } from '@/lib/workspaces-api'
import { normalizeNoteHref } from '@/lib/markdown-display'
import {
  activeWorkspaceId,
  registerWorkspaceNavigator,
  rememberWorkspaceId,
  scopedUrl,
  selectWorkspace,
  workspaceIdOf,
} from '@/lib/workspace-scope'

/** Validate both restored selections and explicit links against the current account. */
function ScopeCanonicalizer() {
  const router = useRouter()
  const pathname = usePathname()
  const named = workspaceIdOf(useSearchParams())
  const owner = useWorkspaceAccount()
  useEffect(() => {
    if (!owner || pathname === '/login' || pathname === '/register') return
    const id = named ?? activeWorkspaceId()
    const pin = () => {
      rememberWorkspaceId(id)
      if (named === null) {
        const { pathname, search, hash } = window.location
        router.replace(scopedUrl(`${pathname}${search}${hash}`, id))
      }
    }
    if (!id) {
      pin()
      return
    }

    let alive = true
    const href = window.location.href
    void listWorkspaces()
      .then(rows => {
        if (!alive || href !== window.location.href || owner !== recoveryPrincipal()) return
        const row = rows.find(row => row.workspace_id === id && row.kind === 'workspace')
        if (row && !row.archived) {
          pin()
          return
        }
        // Archived history links may still open their conversation. Never
        // resume the archived workspace for a new conversation or fresh tab.
        rememberWorkspaceId('')
        if (row?.archived && named && /^\/chat\/[^/]+\/?$/.test(pathname)) return
        const fallback = pathname === '/settings/workspace' ? pathname : `/${pathname.split('/')[1] || 'chat'}`
        router.replace(scopedUrl(fallback, ''))
      })
      .catch(() => undefined)
    return () => { alive = false }
  }, [owner, named, pathname, router])
  return null
}

/** Cross-store navigation disposes client runtimes. Only a link that names a workspace leaves this one. */
export function WorkspaceNavigation() {
  const router = useRouter()
  useEffect(() => registerWorkspaceNavigator(router.push, router.replace), [router])
  useEffect(() => {
    const follow = (event: MouseEvent) => {
      const anchor = (event.target as Element).closest?.('a[href]') as HTMLAnchorElement | null
      if (!anchor || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
          event.button !== 0 || anchor.target === '_blank' || anchor.hasAttribute('download')) return
      const url = new URL(anchor.href)
      if (url.origin !== window.location.origin) return
      // Note pages saved by older answers may link to the bare document id
      // instead of /co-writer/<id>. Follow them where they meant to go.
      const href = `${url.pathname}${url.search}${url.hash}`
      const noteHref = normalizeNoteHref(href)
      const destination = new URL(noteHref, window.location.origin)
      const target = workspaceIdOf(destination.searchParams)
      if (target !== null && target !== activeWorkspaceId()) {
        event.preventDefault()
        event.stopImmediatePropagation()
        void selectWorkspace(target, destination.toString())
        return
      }
      if (noteHref !== href) {
        event.preventDefault()
        event.stopImmediatePropagation()
        router.push(noteHref)
      }
    }
    document.addEventListener('click', follow, true)
    return () => document.removeEventListener('click', follow, true)
  }, [router])
  return (
    <Suspense>
      <ScopeCanonicalizer />
    </Suspense>
  )
}
