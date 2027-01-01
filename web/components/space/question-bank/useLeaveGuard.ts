'use client'

import { useEffect, useRef } from 'react'
import { showsSettings } from '@/lib/page-cover'

/** The same-tab, same-site address a plain click is about to open, if any. */
export function clickedAddress(event: MouseEvent): URL | null {
  const anchor = (event.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
  if (
    !anchor ||
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey ||
    (anchor.target && anchor.target !== '_self') ||
    anchor.hasAttribute('download')
  )
    return null
  const url = new URL(anchor.href, window.location.href)
  return url.origin === window.location.origin ? url : null
}

/**
 * Asks before a page with unsaved work is left by a link, by Back/Forward, or
 * by closing or reloading the tab.
 *
 * `confirmLeave` answers for in-app exits; `unsaved` decides on the browser's
 * own prompt. Next has no event for navigation started in code, so callers
 * must keep the work themselves when they unmount without having been asked.
 */
export function useLeaveGuard(unsaved: () => boolean, confirmLeave: () => boolean) {
  const guard = useRef({ unsaved, confirmLeave })
  const home = useRef<{ pathname: string; href: string; state: unknown } | null>(null)
  useEffect(() => {
    guard.current = { unsaved, confirmLeave }
    const { pathname, href } = window.location
    // Settings opens over the page and changes the address under it.
    if (!home.current || home.current.pathname === pathname)
      home.current = { pathname, href, state: window.history.state }
  })

  useEffect(() => {
    const stays = (url: { pathname: string }) =>
      url.pathname === home.current?.pathname || showsSettings(url.pathname.split('/').slice(1))
    const onClick = (event: MouseEvent) => {
      const url = clickedAddress(event)
      if (!url || stays(url) || guard.current.confirmLeave()) return
      event.preventDefault()
      event.stopImmediatePropagation()
    }
    const onPopState = (event: PopStateEvent) => {
      if (stays(window.location) || guard.current.confirmLeave()) return
      // The address has already moved. Keep the router from following it, and
      // put this page's own entry (with the router's state) back on top.
      event.stopImmediatePropagation()
      if (home.current) window.history.pushState(home.current.state, '', home.current.href)
    }
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!guard.current.unsaved()) return
      event.preventDefault()
      event.returnValue = ''
    }
    // On window, in the capture phase: ahead of the router and of every link.
    window.addEventListener('click', onClick, true)
    window.addEventListener('popstate', onPopState, true)
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => {
      window.removeEventListener('click', onClick, true)
      window.removeEventListener('popstate', onPopState, true)
      window.removeEventListener('beforeunload', onBeforeUnload)
    }
  }, [])
}
