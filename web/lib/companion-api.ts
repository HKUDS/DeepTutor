import { apiFetch, apiUrl } from '@/lib/api'

export interface Agreement {
  agreement_id: string
  frequency: 'once' | 'daily' | 'weekly'
  at: string
  weekdays: number[]
  timezone: string
  content: string
  status: 'active' | 'paused'
  next_run: string | null
  source: 'chat' | 'companion' | 'list' | 'migrated'
}

export interface ContactSettings {
  paused: boolean
  timezone: string
  daily_cap: number
  quiet_start: string
  quiet_end: string
}

export interface CompanionState {
  companion_id: string
  name: string
  main_session_key: string
  unread_count: number
  latest_unread: string | null
  agreements: Agreement[]
  settings: ContactSettings
  last_delivery: { im_status: string; web_at_ms: number } | null
}

type Preview = CompanionState | { companion_id: null; unread_count: 0 }
async function request<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const res = await apiFetch(
    apiUrl('/api/partners/companion/' + path),
    body === undefined
      ? { cache: 'no-store' }
      : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
  )
  if (!res.ok) throw new Error(String(res.status))
  return res.json()
}

export const companionApi = {
  state: () => request<Preview>('state'),
  open: () =>
    request<CompanionState>('open', { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  read: (message_id: string) =>
    request<Pick<CompanionState, 'unread_count' | 'latest_unread'>>('read', { message_id }),
  saveSettings: (values: ContactSettings) => request<CompanionState>('settings', values, 'PATCH'),
  change: (action: 'create' | 'update' | 'pause' | 'resume' | 'cancel', data: Partial<Agreement>) =>
    request<{ agreement_id: string; status: string; outcome?: string }>('agreements', {
      action,
      ...data,
    }),
}
