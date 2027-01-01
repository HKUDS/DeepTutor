'use client'

import { useContext, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSelectedLayoutSegments } from 'next/navigation'
// Next has no public way to hold a subtree on its own route while a
// parallel slot moves on; these are the contexts its navigation hooks read.
import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime'
import {
  NavigationPromisesContext,
  PathnameContext,
  PathParamsContext,
  ReadonlyURLSearchParams,
  SearchParamsContext,
  createDevToolsInstrumentedPromise,
} from 'next/dist/shared/lib/hooks-client-context.shared-runtime'
import { SETTINGS_RETURN_KEY } from '@/components/settings/SettingsReturnTracker'
import { setCoveredPath, showsSettings } from '@/lib/page-cover'
import { workspaceIdOf } from '@/lib/workspace-scope'
import { browserStorage } from '@/shared/storage'

/**
 * Keeps the page mounted, unchanged and out of reach while Settings is open
 * over it. The address changes to `/settings/…`, but the page must go on
 * seeing its own route: otherwise the sidebar would lose its selection and a
 * partner page the conversation named in its query.
 */
export default function PageBehindSettings({ children }: { children: ReactNode }) {
  const pathname = useContext(PathnameContext)
  const search = useContext(SearchParamsContext)
  const params = useContext(PathParamsContext)
  const router = useContext(AppRouterContext)
  const opened = showsSettings(useSelectedLayoutSegments('modal') ?? [])

  const [held, setHeld] = useState({ pathname, search, params })
  // Opened directly, Settings has no page behind it to hold.
  const covered = opened && !showsSettings(held.pathname?.split('/').slice(1) ?? [])
  if (
    !covered &&
    (held.pathname !== pathname || held.search !== search || held.params !== params)
  )
    setHeld({ pathname, search, params })
  const route = covered ? held : { pathname, search, params }

  // Switching workspace inside Settings still reaches the page behind it.
  const liveWorkspace = search ? workspaceIdOf(search) : null
  const routeSearch = useMemo(() => {
    if (!covered || liveWorkspace === null || !route.search) return route.search
    if (workspaceIdOf(route.search) === liveWorkspace) return route.search
    const next = new URLSearchParams(route.search)
    next.delete('workspace')
    next.set('dt_workspace', liveWorkspace)
    return next
  }, [covered, liveWorkspace, route.search])

  // In development Next's hooks read these promises instead of the contexts;
  // in production there are none.
  const livePromises = useContext(NavigationPromisesContext)
  const promises = useMemo(
    () =>
      livePromises && {
        ...livePromises,
        pathname: createDevToolsInstrumentedPromise('usePathname', route.pathname ?? ''),
        searchParams: createDevToolsInstrumentedPromise(
          'useSearchParams',
          new ReadonlyURLSearchParams(routeSearch ?? undefined)
        ),
        params: createDevToolsInstrumentedPromise('useParams', route.params ?? {}),
      },
    [livePromises, route.params, route.pathname, routeSearch]
  )

  const coveredRef = useRef(covered)
  useLayoutEffect(() => {
    coveredRef.current = covered
    setCoveredPath(covered ? held.pathname : null)
    return () => setCoveredPath(null)
  }, [covered, held.pathname])

  // A page finishing its own work (a new chat receiving its id) may navigate.
  // Behind Settings that becomes where Settings returns to, so it can neither
  // close the card nor drop an unsaved draft.
  const pageRouter = useMemo(() => {
    if (!router) return router
    const defer =
      (navigate: typeof router.push): typeof router.push =>
      (href, options) => {
        if (coveredRef.current) browserStorage.writeRaw('session', SETTINGS_RETURN_KEY, href)
        else navigate(href, options)
      }
    return { ...router, push: defer(router.push), replace: defer(router.replace) }
  }, [router])

  return (
    <AppRouterContext.Provider value={pageRouter}>
      <NavigationPromisesContext.Provider value={promises}>
        <PathnameContext.Provider value={route.pathname}>
          <SearchParamsContext.Provider value={routeSearch}>
            <PathParamsContext.Provider value={route.params}>
              <div
                data-page-covered={covered || undefined}
                inert={covered || undefined}
                className={covered ? 'isolate' : undefined}
              >
                {children}
              </div>
            </PathParamsContext.Provider>
          </SearchParamsContext.Provider>
        </PathnameContext.Provider>
      </NavigationPromisesContext.Provider>
    </AppRouterContext.Provider>
  )
}
