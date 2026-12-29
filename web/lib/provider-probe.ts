import { apiFetch, apiUrl } from './api'
import type { Discovery, ProviderRef, ServiceName } from './model-catalog-types'

/** The connection on screen. Masked keys are resolved by the server from its ids. */
export type ProviderProbeInput = {
  binding: string
  base_url: string
  api_key?: string | string[]
  api_version?: string
  api_format?: string
  extra_headers?: Record<string, string> | string
  proxy?: string
  service: ServiceName
  profile_id?: string
  connection_id?: string
  credentials_from?: ProviderRef
}

const PROBE_TIMEOUT_MS = 35_000

/**
 * Check a connection and list its models. Never saves and never runs a model.
 *
 * Failures come back as a status rather than an exception, so callers always
 * have something to show. Returns null only when the caller itself cancelled.
 */
export async function probeProvider(
  input: ProviderProbeInput,
  signal?: AbortSignal
): Promise<Discovery | null> {
  const request = new AbortController()
  const cancel = () => request.abort()
  signal?.addEventListener('abort', cancel)
  const timeout = setTimeout(cancel, PROBE_TIMEOUT_MS)
  const failed = (status: string): Discovery => ({
    status,
    models: [],
    checked_at: new Date().toISOString(),
  })
  try {
    const response = await apiFetch(apiUrl('/api/settings/test-provider'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
      signal: request.signal,
    })
    const payload = await response.json()
    if (signal?.aborted) return null
    return response.ok
      ? { ...payload, models: payload.models ?? [], checked_at: new Date().toISOString() }
      : failed('http_error')
  } catch {
    if (signal?.aborted) return null
    return failed(request.signal.aborted ? 'timeout' : 'unreachable')
  } finally {
    clearTimeout(timeout)
    signal?.removeEventListener('abort', cancel)
  }
}
