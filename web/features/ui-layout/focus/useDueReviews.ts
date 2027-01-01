'use client'

import { useEffect, useState } from 'react'
import { readClientCache, withClientCache } from '@/lib/client-cache'
import { getPracticeSummary, type PracticeSummary } from '@/lib/practice-api'

const CACHE_KEY = 'focus:practice-summary'

/** Today's practice, shared by the chat home and the learning overview. */
export function useDueReviews(): PracticeSummary | null {
  const [summary, setSummary] = useState<PracticeSummary | null>(
    () => readClientCache<PracticeSummary>(CACHE_KEY) ?? null
  )
  useEffect(() => {
    let alive = true
    const refresh = () => {
      withClientCache(CACHE_KEY, getPracticeSummary, { force: true })
        .then(next => {
          if (alive) setSummary(next)
        })
        // A missing count only hides the card; the practice page reports errors.
        .catch(() => undefined)
    }
    refresh()
    window.addEventListener('focus', refresh)
    return () => {
      alive = false
      window.removeEventListener('focus', refresh)
    }
  }, [])
  return summary
}
