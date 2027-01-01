import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useCaptionTranscription } from '@/app/(shell)/(workspace)/learning/language/listening/useCaptionTranscription'
import { useCaptionTranslation } from '@/app/(shell)/(workspace)/learning/language/listening/useCaptionTranslation'
import { useSpeechAnalysis } from '@/app/(shell)/(workspace)/learning/language/listening/useSpeechAnalysis'
import {
  analyzeListeningSpeech,
  loadListeningSpeechAnalyses,
  loadListeningTranscriptionStatus,
  loadListeningTranslations,
  streamListeningTranscription,
  streamListeningTranslations,
  type ListeningCaptionTrack,
  type ListeningSpeechAnalysisResult,
} from '@/app/(shell)/(workspace)/learning/language/listening/media'
import { initI18n } from '@/i18n/init'

vi.mock('@/app/(shell)/(workspace)/learning/language/listening/media', async importOriginal => ({
  ...await importOriginal<typeof import('@/app/(shell)/(workspace)/learning/language/listening/media')>(),
  analyzeListeningSpeech: vi.fn(),
  loadListeningSpeechAnalyses: vi.fn(),
  loadListeningTranscriptionStatus: vi.fn(),
  loadListeningTranslations: vi.fn(),
  streamListeningTranscription: vi.fn(),
  streamListeningTranslations: vi.fn(),
}))

initI18n('en')

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(finish => { resolve = finish })
  return { promise, resolve }
}

const sentence = 'Hello everyone.'
const cues = [{ start_seconds: 1, end_seconds: 3, text: sentence }]
const getCaptionText = () => sentence

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(loadListeningSpeechAnalyses).mockResolvedValue({})
  vi.mocked(loadListeningTranslations).mockResolvedValue({ translations: {}, active: false })
  vi.mocked(loadListeningTranscriptionStatus).mockResolvedValue({
    active: false, stage: 'idle', completed: 0, total: 0,
  })
})

it('clears translation state on session change without letting an old stream stop the new one', async () => {
  const oldStream = deferred<void>()
  const newStream = deferred<void>()
  const stream = vi.mocked(streamListeningTranslations)
  stream.mockReturnValueOnce(oldStream.promise).mockReturnValueOnce(newStream.promise)
  const { result, rerender } = renderHook(
    ({ sessionId }) => useCaptionTranslation({ sessionId, hasCaptions: true, captionRows: cues }),
    { initialProps: { sessionId: 'first' } },
  )

  act(() => result.current.handleTranslateButtonClick())
  const [, , oldEvent, oldSignal] = stream.mock.calls[0]
  act(() => oldEvent({ type: 'batch', translations: { [sentence]: '旧译文' }, completed: 1, total: 1 }))
  expect(result.current.captionTranslations[sentence]).toBe('旧译文')

  rerender({ sessionId: 'second' })
  expect(oldSignal.aborted).toBe(true)
  expect(result.current.captionTranslations).toEqual({})
  expect(result.current.translatingCaptions).toBe(false)
  act(() => result.current.handleTranslateButtonClick())
  await act(async () => oldStream.resolve())
  expect(result.current.translatingCaptions).toBe(true)
  const [, , newEvent] = stream.mock.calls[1]
  act(() => newEvent({ type: 'batch', translations: { [sentence]: '新译文' }, completed: 1, total: 1 }))
  await act(async () => {
    newEvent({ type: 'done', completed: 1, total: 1 })
    newStream.resolve()
  })
  expect(result.current.captionTranslations[sentence]).toBe('新译文')
  expect(result.current.translatingCaptions).toBe(false)
})

it('clears transcription progress on session change and only accepts the current stream', async () => {
  const oldStream = deferred<void>()
  const newStream = deferred<void>()
  const stream = vi.mocked(streamListeningTranscription)
  stream.mockReturnValueOnce(oldStream.promise).mockReturnValueOnce(newStream.promise)
  const onTrackGenerated = vi.fn()
  const { result, rerender } = renderHook(
    ({ sessionId }) => useCaptionTranscription({
      sessionId, canTranscribeMedia: true, isAudioLink: true, onTrackGenerated,
    }),
    { initialProps: { sessionId: 'first' } },
  )
  act(() => result.current.startCaptionTranscription())
  const [, oldEvent, oldSignal] = stream.mock.calls[0]
  expect(result.current.transcribingCaptions).toBe(true)
  rerender({ sessionId: 'second' })
  expect(oldSignal.aborted).toBe(true)
  expect(result.current.transcribingCaptions).toBe(false)
  act(() => result.current.startCaptionTranscription())
  const track: ListeningCaptionTrack = { name: 'generated.vtt', cues, offset_seconds: 0 }
  await act(async () => {
    oldEvent({ type: 'done', track, completed: 1, total: 1 })
    oldStream.resolve()
  })
  expect(onTrackGenerated).not.toHaveBeenCalled()
  expect(result.current.transcribingCaptions).toBe(true)
  const [, newEvent] = stream.mock.calls[1]
  await act(async () => {
    newEvent({ type: 'done', track, completed: 1, total: 1 })
    newStream.resolve()
  })
  expect(onTrackGenerated).toHaveBeenCalledWith('second', track)
  expect(result.current.transcribingCaptions).toBe(false)
})

it('does not let a previous session speech request clear loading state for the same sentence', async () => {
  const oldRequest = deferred<ListeningSpeechAnalysisResult>()
  const newRequest = deferred<ListeningSpeechAnalysisResult>()
  const analyze = vi.mocked(analyzeListeningSpeech)
  analyze.mockReturnValueOnce(oldRequest.promise).mockReturnValueOnce(newRequest.promise)
  const { result, rerender } = renderHook(
    ({ sessionId }) => useSpeechAnalysis({
      sessionId, hasCaptions: true, captionCount: 1, captionSourceText: getCaptionText,
    }),
    { initialProps: { sessionId: 'first' } },
  )
  const analysisResult: ListeningSpeechAnalysisResult = {
    key: sentence,
    analysis: {
      sentence, annotated_text: sentence, items: [], note: '', accent: 'en-US',
      language: 'en', analyzed_at: '',
    },
    cached: false,
  }
  act(() => result.current.speechAnalysisProps!.onToggle(0))
  const oldSignal = analyze.mock.calls[0][2]
  expect(result.current.speechAnalysisProps!.loading.has(sentence)).toBe(true)
  rerender({ sessionId: 'second' })
  expect(oldSignal.aborted).toBe(true)
  expect(result.current.speechAnalysisProps!.loading.size).toBe(0)
  expect(result.current.speechAnalysisProps!.expanded.size).toBe(0)
  act(() => result.current.speechAnalysisProps!.onToggle(0))
  await act(async () => oldRequest.resolve(analysisResult))
  expect(result.current.speechAnalysisProps!.loading.has(sentence)).toBe(true)
  expect(result.current.speechAnalysisProps!.analyses).toEqual({})
  await act(async () => newRequest.resolve(analysisResult))
  await waitFor(() => expect(result.current.speechAnalysisProps!.analyses[sentence]).toEqual(analysisResult.analysis))
  expect(result.current.speechAnalysisProps!.loading.has(sentence)).toBe(false)
})
