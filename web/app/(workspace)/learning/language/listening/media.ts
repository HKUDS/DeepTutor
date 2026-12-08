import type { SchemaListeningCaptions, SchemaListeningSession, SchemaListeningSource } from '@/contracts/generated/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { requestJson } from '@/shared/api/client'

export type ListeningSource = SchemaListeningSource
export type ListeningCaptions = SchemaListeningCaptions
export type ListeningMedia = SchemaListeningSession['media']

export type ListeningImport = { url: string } | { file: File; kind: 'audio' | 'video' }

const AUDIO_EXTENSIONS = ['mp3', 'm4a', 'aac', 'wav', 'ogg', 'oga', 'opus', 'flac']

export const audioFileAccept = ['audio/*', ...AUDIO_EXTENSIONS.map(extension => `.${extension}`)].join(',')

export function isAudioLink(value: string): boolean {
  try {
    const url = new URL(value)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return false

    const name = decodeURIComponent(url.pathname.split('/').at(-1) ?? '')
    const extension = name.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase()
    return extension !== undefined && AUDIO_EXTENSIONS.includes(extension)
  } catch {
    return false
  }
}

export async function createListeningSession(input: ListeningImport, requestId: string, signal: AbortSignal) {
  const body = new FormData()
  body.set('request_id', requestId)
  if ('file' in input) {
    body.set('file', input.file)
    body.set('kind', input.kind)
  } else {
    const url = isAudioLink(input.url)
      ? new URL(input.url).href
      : (await resolveListeningLink(input.url, signal)).original_url
    body.set('url', url)
  }
  return requestJson<SchemaListeningSession>('/api/listening/sessions', { method: 'POST', body, signal })
}

export function listeningFileUrl(sessionId: string) {
  return scopedUrl(`/api/listening/sessions/${encodeURIComponent(sessionId)}/media`)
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
