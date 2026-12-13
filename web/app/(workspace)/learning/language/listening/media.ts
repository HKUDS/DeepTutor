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
const VIDEO_EXTENSIONS = ['mp4', 'webm', 'mov', 'm4v', 'mkv']

export const audioFileAccept = ['audio/*', ...AUDIO_EXTENSIONS.map(extension => `.${extension}`)].join(',')
export const videoFileAccept = ['video/*', ...VIDEO_EXTENSIONS.map(extension => `.${extension}`)].join(',')

export type DetectedLinkSource = 'youtube' | 'bilibili' | 'audio' | null

export function detectLinkSource(value: string): DetectedLinkSource {
  const trimmed = value.trim()
  if (!trimmed) return null
  if (isAudioLink(trimmed)) return 'audio'
  try {
    const parsed = new URL(trimmed)
    if (!['https:', 'http:'].includes(parsed.protocol)) return null
    const host = parsed.hostname.toLowerCase().replace(/^www\./, '')
    if (host === 'youtu.be' || host === 'youtube.com' || host.endsWith('.youtube.com')) return 'youtube'
    if (host === 'bilibili.com' || host.endsWith('.bilibili.com') || host === 'b23.tv') return 'bilibili'
    return null
  } catch {
    return null
  }
}

export function detectLocalMediaKind(file: File): 'audio' | 'video' | null {
  if (file.type.startsWith('audio/')) return 'audio'
  if (file.type.startsWith('video/')) return 'video'
  const extension = file.name.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase()
  if (!extension) return null
  if (AUDIO_EXTENSIONS.includes(extension)) return 'audio'
  if (VIDEO_EXTENSIONS.includes(extension)) return 'video'
  return null
}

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

export function loadListeningCaptions(sessionId: string, source: ListeningSource, signal: AbortSignal) {
  return requestJson<ListeningCaptions>('/api/listening/captions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, url: source.original_url }),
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

// Keep reads, cancellation and reconnects on the player's subtitle target.
const subtitleTarget = 'zh'

function listeningTranslationsUrl(sessionId: string) {
  return `/api/listening/sessions/${encodeURIComponent(sessionId)}/translations`
}

export async function loadListeningTranslations(
  sessionId: string,
  signal: AbortSignal,
): Promise<ListeningTranslationMap> {
  const response = await requestJson<ListeningTranslationMap | null>(
    `${listeningTranslationsUrl(sessionId)}?target_language=${subtitleTarget}`,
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
  return requestVoid(`${listeningTranslationsUrl(sessionId)}/cancel?target_language=${subtitleTarget}`, { method: 'POST' })
}

async function readSseStream<T extends { type: string }>(
  response: Response,
  fallbackMessage: string,
  onEvent: (event: T) => void,
): Promise<void> {
  if (!response.ok) {
    throw new ApiError({
      code: `http_${response.status}`,
      message: response.statusText || fallbackMessage,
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
      const parsed = JSON.parse(dataLines.join('\n')) as T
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
    body: JSON.stringify({ target_language: subtitleTarget, ...payload }),
    signal,
  })
  await readSseStream(response, 'Subtitle translation request failed', onEvent)
}

export async function subscribeListeningTranslations(
  sessionId: string,
  onEvent: (event: ListeningTranslationStreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await apiFetch(`${listeningTranslationsUrl(sessionId)}/stream?target_language=${subtitleTarget}`, {
    method: 'GET',
    headers: { Accept: 'text/event-stream' },
    cache: 'no-store',
    signal,
  })
  await readSseStream(response, 'Subtitle translation request failed', onEvent)
}

export type ListeningTranscriptionStage = 'idle' | 'downloading' | 'extracting' | 'transcribing'

export type ListeningTranscriptionStatus = {
  active: boolean
  stage: ListeningTranscriptionStage
  completed: number
  total: number
}

export type ListeningTranscriptionStreamEvent =
  | { type: 'start'; stage: ListeningTranscriptionStage; completed: number; total: number }
  | { type: 'progress'; stage: ListeningTranscriptionStage; completed: number; total: number }
  | { type: 'done'; track: ListeningCaptionTrack | null; completed: number; total: number }
  | { type: 'error'; code?: string; message: string }

function listeningTranscriptionUrl(sessionId: string) {
  return `/api/listening/sessions/${encodeURIComponent(sessionId)}/captions/transcribe`
}

export async function loadListeningTranscriptionStatus(
  sessionId: string,
  signal: AbortSignal,
): Promise<ListeningTranscriptionStatus> {
  const response = await requestJson<ListeningTranscriptionStatus | null>(
    listeningTranscriptionUrl(sessionId),
    { signal, cache: 'no-store' },
  )
  return {
    active: Boolean(response?.active),
    stage: response?.stage ?? 'idle',
    completed: response?.completed ?? 0,
    total: response?.total ?? 0,
  }
}

export function cancelListeningTranscription(sessionId: string) {
  return requestVoid(`${listeningTranscriptionUrl(sessionId)}/cancel`, { method: 'POST' })
}

export async function streamListeningTranscription(
  sessionId: string,
  onEvent: (event: ListeningTranscriptionStreamEvent) => void,
  signal: AbortSignal,
  payload?: { language?: string },
): Promise<void> {
  const response = await apiFetch(`${listeningTranscriptionUrl(sessionId)}/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(payload ?? {}),
    signal,
  })
  await readSseStream(response, 'Caption generation request failed', onEvent)
}

export async function subscribeListeningTranscription(
  sessionId: string,
  onEvent: (event: ListeningTranscriptionStreamEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await apiFetch(`${listeningTranscriptionUrl(sessionId)}/stream`, {
    method: 'GET',
    headers: { Accept: 'text/event-stream' },
    cache: 'no-store',
    signal,
  })
  await readSseStream(response, 'Caption generation request failed', onEvent)
}

export function formatCueTime(seconds: number) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  const remainder = String(Math.floor(seconds) % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}

export type PlaybackRange = { start: number; end: number }
export const PLAYBACK_RANGE_MARKERS = { start: 'A', end: 'B' } as const
