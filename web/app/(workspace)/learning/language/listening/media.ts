import type { SchemaListeningCaptions, SchemaListeningSource } from '@/contracts/generated/api'
import { requestJson } from '@/shared/api/client'

export type ListeningSource = SchemaListeningSource
export type ListeningCaptions = SchemaListeningCaptions

export function resolveListeningLink(url: string, signal: AbortSignal) {
  return requestJson<ListeningSource>('/api/listening/resolve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
    signal,
  })
}

export function loadListeningCaptions(source: ListeningSource, signal: AbortSignal) {
  return requestJson<ListeningCaptions>('/api/listening/captions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url: source.original_url }),
    signal,
  })
}

export function formatCueTime(seconds: number) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  const remainder = String(Math.floor(seconds) % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}
