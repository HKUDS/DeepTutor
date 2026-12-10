import type { SchemaListeningCaptions, SchemaListeningCaptionTrack, SchemaListeningSession, SchemaListeningSource } from '@/contracts/generated/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { apiFetch, requestJson, requestVoid } from '@/shared/api/client'
import { ApiError } from '@/shared/api/errors'

export type ListeningSource = SchemaListeningSource
export type ListeningCaptions = SchemaListeningCaptions
export type ListeningCaptionTrack = SchemaListeningCaptionTrack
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

function listeningCaptionTrackUrl(sessionId: string) {
  return `/api/listening/sessions/${encodeURIComponent(sessionId)}/captions`
}

export function loadListeningCaptionTrack(sessionId: string, signal: AbortSignal) {
  return requestJson<ListeningCaptionTrack | null>(listeningCaptionTrackUrl(sessionId), { signal, cache: 'no-store' })
}

export function saveListeningCaptionTrack(sessionId: string, track: ListeningCaptionTrack, signal: AbortSignal) {
  return requestVoid(listeningCaptionTrackUrl(sessionId), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(track),
    signal,
  })
}

export function removeListeningCaptionTrack(sessionId: string, signal: AbortSignal) {
  return requestVoid(listeningCaptionTrackUrl(sessionId), { method: 'DELETE', signal })
}

export type SpeechPhenomenonKind = 'stress' | 'linking' | 'weak_form' | 'elision_change'

export type ListeningSpeechAnalysisItem = {
  kind: SpeechPhenomenonKind
  target: string
  pronunciation: string
  explanation: string
}

export type ListeningSpeechAnalysis = {
  sentence: string
  annotated_text: string
  items: ListeningSpeechAnalysisItem[]
  note: string
  accent: 'en-US'
  language: string
  analyzed_at: string
}

export type ListeningSpeechAnalysisMap = {
  analyses: Record<string, ListeningSpeechAnalysis>
}

export type ListeningSpeechAnalysisResult = {
  key: string
  analysis: ListeningSpeechAnalysis
  cached: boolean
}

export type AnalyzeListeningSpeechPayload = {
  sentence: string
  previous_sentences?: string[]
  next_sentences?: string[]
  language?: string
  force?: boolean
}

export function normalizeSpeechSentence(sentence: string) {
  return sentence.replace(/\s+/g, ' ').trim()
}

function listeningSpeechAnalysesUrl(sessionId: string) {
  return `/api/listening/sessions/${encodeURIComponent(sessionId)}/speech-analyses`
}

export async function loadListeningSpeechAnalyses(
  sessionId: string,
  signal: AbortSignal,
): Promise<Record<string, ListeningSpeechAnalysis>> {
  const response = await requestJson<ListeningSpeechAnalysisMap | null>(
    listeningSpeechAnalysesUrl(sessionId),
    { signal, cache: 'no-store' },
  )
  return response?.analyses ?? {}
}

export function analyzeListeningSpeech(
  sessionId: string,
  payload: AnalyzeListeningSpeechPayload,
  signal: AbortSignal,
) {
  return requestJson<ListeningSpeechAnalysisResult>(listeningSpeechAnalysesUrl(sessionId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
}

export type ListeningTranslationMap = {
  translations: Record<string, string>
  active?: boolean
  completed?: number
  total?: number
}

export type ListeningTranslationStreamEvent =
  | { type: 'start'; total: number; completed: number }
  | { type: 'batch'; translations: Record<string, string>; completed: number; total: number }
  | { type: 'done'; total: number; completed: number }
  | { type: 'error'; code?: string; message: string }

export type TranslateListeningCaptionsPayload = {
  sentences: string[]
  target_language?: string
  force?: boolean
}

function listeningTranslationsUrl(sessionId: string) {
  return `/api/listening/sessions/${encodeURIComponent(sessionId)}/translations`
}

export async function loadListeningTranslations(
  sessionId: string,
  signal: AbortSignal,
): Promise<ListeningTranslationMap> {
  const response = await requestJson<ListeningTranslationMap | null>(
    listeningTranslationsUrl(sessionId),
    { signal, cache: 'no-store' },
  )
  return {
    translations: response?.translations ?? {},
    active: Boolean(response?.active),
    completed: response?.completed ?? 0,
    total: response?.total ?? 0,
  }
}

export function clearListeningTranslations(sessionId: string, signal?: AbortSignal) {
  return requestVoid(listeningTranslationsUrl(sessionId), { method: 'DELETE', signal })
}

export function cancelListeningTranslations(sessionId: string) {
  return requestVoid(`${listeningTranslationsUrl(sessionId)}/cancel`, { method: 'POST' })
}

async function readTranslationSse(
  response: Response,
  onEvent: (event: ListeningTranslationStreamEvent) => void,
): Promise<void> {
  if (!response.ok) {
    throw new ApiError({
      code: `http_${response.status}`,
      message: response.statusText || 'Subtitle translation request failed',
      retryable: response.status >= 500,
      scope: 'network',
      status: response.status,
    })
  }
  const reader = response.body?.getReader()
  if (!reader) return

  const decoder = new TextDecoder()
  let buffer = ''

  const flushBlock = (block: string) => {
    const dataLines = block
      .split('\n')
      .filter(line => line.startsWith('data:'))
      .map(line => line.slice(5).trimStart())
    if (dataLines.length === 0) return
    try {
      const parsed = JSON.parse(dataLines.join('\n')) as ListeningTranslationStreamEvent
      if (parsed && typeof parsed.type === 'string') onEvent(parsed)
    } catch {
      // Ignore malformed SSE fragments.
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, '\n')
      let boundary = buffer.indexOf('\n\n')
      while (boundary !== -1) {
        const block = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        if (block.trim()) flushBlock(block)
        boundary = buffer.indexOf('\n\n')
      }
    }
    buffer += decoder.decode().replace(/\r\n?/g, '\n')
    if (buffer.trim()) flushBlock(buffer)
  } finally {
    reader.releaseLock()
  }
}

export async function streamListeningTranslations(
  sessionId: string,
  payload: TranslateListeningCaptionsPayload,
  onEvent: (event: ListeningTranslationStreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await apiFetch(`${listeningTranslationsUrl(sessionId)}/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(payload),
    signal,
  })
  await readTranslationSse(response, onEvent)
}

export async function subscribeListeningTranslations(
  sessionId: string,
  onEvent: (event: ListeningTranslationStreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await apiFetch(`${listeningTranslationsUrl(sessionId)}/stream`, {
    method: 'GET',
    headers: { Accept: 'text/event-stream' },
    cache: 'no-store',
    signal,
  })
  await readTranslationSse(response, onEvent)
}

export function formatCueTime(seconds: number) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  const remainder = String(Math.floor(seconds) % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}

export type PlaybackRange = { start: number; end: number }
export const PLAYBACK_RANGE_MARKERS = { start: 'A', end: 'B' } as const
