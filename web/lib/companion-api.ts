import { apiFetch, apiUrl } from '@/lib/api'

export interface StudyChannel {
  topic: string
  name: string
  notes: string
  archived: boolean
  unread_count: number
  latest_unread: string | null
}

export interface Agreement {
  topic?: string
  agreement_id: string
  can_authorize_once?: boolean
  revision?: number
  delivery?: 'required' | 'conditional'
  frequency: 'once' | 'daily' | 'weekly'
  at: string
  weekdays: number[]
  timezone: string
  content: string
  status: 'active' | 'paused'
  next_run: string | null
  source: 'chat' | 'companion' | 'list' | 'migrated'
}

export interface Attention {
  id: string
  revision: number
  topic: string
  content: string
  status: 'active' | 'paused'
  timezone: string
  at: string
  until_ms: number
  next_run_at_ms: number | null
  revisit_at_ms: number | null
}

interface FollowUp {
  source: string
  topic: string
  content: string
  check_at_ms: number | null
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
  channels?: StudyChannel[]
  tasks?: { id: string; name: string; topic: string; enabled: boolean }[]
  unread_count: number
  latest_unread: string | null
  agreements: Agreement[]
  attention?: Attention[]
  follow_ups?: FollowUp[]
  settings: ContactSettings & { history_search: boolean }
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
  createChannel: (name: string) => request<{ topic: string }>('channels', { name }),
  editChannel: (
    topic: string,
    change: Partial<Pick<StudyChannel, 'notes' | 'name' | 'archived'>>
  ) => request<{ topic: string }>('channels/' + encodeURIComponent(topic), change, 'PATCH'),
  state: () => request<Preview>('state'),
  open: () =>
    request<CompanionState>('open', { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  read: (message_id: string) =>
    request<Pick<CompanionState, 'unread_count' | 'latest_unread'>>('read', { message_id }),
  saveSettings: (values: Partial<CompanionState['settings']>) =>
    request<CompanionState>('settings', values, 'PATCH'),
  grantAttention: (
    data: Pick<Attention, 'topic' | 'content' | 'timezone' | 'at'> & { until: string }
  ) => request<Attention>('attention', data),
  changeAttention: ({ id, topic, revision }: Attention, action: 'pause' | 'resume' | 'revoke') =>
    request('attention', { id, topic, revision, action }, 'PATCH'),
  allowOnce: ({ agreement_id, topic, next_run, revision }: Agreement) =>
    request<FollowUp>('follow-ups', { agreement_id, topic, next_run, revision }),
  revokeOnce: ({ topic, source }: FollowUp) => request('follow-ups/revoke', { topic, source }),
  change: (action: 'create' | 'update' | 'pause' | 'resume' | 'cancel', data: Partial<Agreement>) =>
    request<{ agreement_id: string; status: string; outcome?: string }>('agreements', {
      action,
      ...data,
    }),
}
