'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import type { Discovery } from '@/lib/model-catalog-types'
import { probeProvider, type ProviderProbeInput } from '@/lib/provider-probe'

/**
 * One connection check at a time. Starting another, cancelling or leaving
 * discards the previous answer, so it can never land on different credentials.
 */
export function useProviderProbe() {
  const [pending, setPending] = useState(false)
  const active = useRef<AbortController | null>(null)
  const cancel = useCallback(() => {
    active.current?.abort()
    active.current = null
    setPending(false)
  }, [])
  const probe = useCallback(async (input: ProviderProbeInput): Promise<Discovery | null> => {
    active.current?.abort()
    const request = new AbortController()
    active.current = request
    setPending(true)
    const result = await probeProvider(input, request.signal)
    if (active.current !== request) return null
    active.current = null
    setPending(false)
    return result
  }, [])
  useEffect(
    () => () => {
      active.current?.abort()
      active.current = null
    },
    []
  )
  return { pending, probe, cancel }
}
