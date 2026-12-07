import type { SchemaListeningCaptions, SchemaListeningSource } from '@/contracts/generated/api'
import { requestJson } from '@/shared/api/client'

export type ListeningSource = SchemaListeningSource
export type ListeningCaptions = SchemaListeningCaptions

const AUDIO_EXTENSIONS = ['mp3', 'm4a', 'aac', 'wav', 'ogg', 'oga', 'opus', 'flac']

export const audioFileAccept = ['audio/*', ...AUDIO_EXTENSIONS.map(extension => `.${extension}`)].join(',')

export type AudioLink = { provider: 'audio-link'; name: string; url: string }

export function resolveAudioLink(value: string): AudioLink | null {
  try {
    const url = new URL(value)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return null

    const name = decodeURIComponent(url.pathname.split('/').at(-1) ?? '')
    const extension = name.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase()
    if (!extension || !AUDIO_EXTENSIONS.includes(extension)) return null

    return { provider: 'audio-link', name, url: url.href }
  } catch {
    return null
  }
}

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
