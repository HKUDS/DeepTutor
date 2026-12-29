'use client'
import { useCallback, useEffect, useRef, useState } from 'react'
import { readClientCache, withClientCache } from '@/lib/client-cache'
import { usePathname } from 'next/navigation'
import { requestJson } from '@/shared/api/client'
import { isApiError } from '@/shared/api/errors'
import { subscribeSessionChanges } from '@/lib/session-events'
import type { PartnerInfo } from '@/lib/partners-api'
import type { PartnerGroup } from '@/lib/partner-groups-api'
export interface PartnerNavigationSession {
  kind: 'partner' | 'group'
  owner_id: string
  owner_name: string
  session_key: string
  title: string
  updated_at: number
}
export interface PartnerNavigationData {
  partners: Pick<
    PartnerInfo,
    'partner_id' | 'name' | 'description' | 'emoji' | 'avatar' | 'color' | 'running' | 'can_manage'
  >[]
  groups: PartnerGroup[]
  sessions: PartnerNavigationSession[]
  unavailable: string[]
}
const CACHE_KEY = 'navigation:partners'
export function usePartnerNavigation(enabled: boolean) {
  const pathname = usePathname()
  const [data, setData] = useState<PartnerNavigationData>(
    () =>
      readClientCache<PartnerNavigationData>(CACHE_KEY) ?? {
        partners: [],
        groups: [],
        sessions: [],
        unavailable: [],
      }
  )
  const [loading, setLoading] = useState(() => !readClientCache<PartnerNavigationData>(CACHE_KEY))
  const [error, setError] = useState<'sign-in' | 'forbidden' | 'failed' | null>(null)
  /** This mount's own request has been answered, not just a cached snapshot drawn. */
  const [settled, setSettled] = useState(false)
  const retryRequest = useRef<(() => void) | null>(null)
  const retry = useCallback(() => retryRequest.current?.(), [])
  useEffect(() => {
    if (!enabled) return
    let alive = true
    let busy = false
    const refresh = async (isRetry = false) => {
      if (document.visibilityState === 'hidden') return
      if (isRetry) {
        setLoading(true)
        setSettled(false)
      }
      if (busy) return
      busy = true
      try {
        const next = await withClientCache(
          CACHE_KEY,
          () =>
            requestJson<PartnerNavigationData>('/api/partners/navigation', {
              signal: AbortSignal.timeout(20000),
            }),
          { force: true }
        )
        if (alive) {
          setData(next)
          setError(null)
        }
      } catch (cause) {
        if (alive) {
          const status = isApiError(cause) ? cause.status : undefined
          setError(status === 401 ? 'sign-in' : status === 403 ? 'forbidden' : 'failed')
        }
      } finally {
        busy = false
        if (alive) {
          setLoading(false)
          setSettled(true)
        }
      }
    }
    retryRequest.current = () => void refresh(true)
    const backgroundRefresh = () => void refresh()
    backgroundRefresh()
    const unsubscribe = subscribeSessionChanges(backgroundRefresh)
    const timer = window.setInterval(backgroundRefresh, 15000)
    window.addEventListener('focus', backgroundRefresh)
    document.addEventListener('visibilitychange', backgroundRefresh)
    return () => {
      alive = false
      retryRequest.current = null
      unsubscribe()
      window.clearInterval(timer)
      window.removeEventListener('focus', backgroundRefresh)
      document.removeEventListener('visibilitychange', backgroundRefresh)
    }
  }, [enabled, pathname])
  return {
    data,
    loading,
    error: error !== null,
    forbidden: error === 'forbidden',
    signIn: error === 'sign-in',
    settled,
    retry,
  }
}
