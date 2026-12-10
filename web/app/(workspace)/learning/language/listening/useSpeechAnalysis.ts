'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/shared/api/errors'
import {
  analyzeListeningSpeech,
  loadListeningSpeechAnalyses,
  normalizeSpeechSentence,
  type ListeningSpeechAnalysis,
} from './media'

export function useSpeechAnalysis({
  sessionId,
  hasCaptions,
  captionCount,
  captionSourceText,
}: {
  sessionId?: string
  hasCaptions: boolean
  captionCount: number
  captionSourceText: (index: number) => string
}) {
  const { i18n } = useTranslation()
  const speechRequests = useRef<Map<string, AbortController>>(new Map())
  const [speechAnalyses, setSpeechAnalyses] = useState<Record<string, ListeningSpeechAnalysis>>({})
  const [expandedSpeechKeys, setExpandedSpeechKeys] = useState<Set<string>>(() => new Set())
  const [loadingSpeechKeys, setLoadingSpeechKeys] = useState<Set<string>>(() => new Set())
  const [speechErrors, setSpeechErrors] = useState<Record<string, string>>({})
  const [stateSessionId, setStateSessionId] = useState(sessionId)

  if (stateSessionId !== sessionId) {
    setStateSessionId(sessionId)
    setSpeechAnalyses({})
    setExpandedSpeechKeys(new Set())
    setLoadingSpeechKeys(new Set())
    setSpeechErrors({})
  }

  const resetSpeechAnalysis = useCallback(() => {
    for (const controller of speechRequests.current.values()) controller.abort()
    speechRequests.current.clear()
    setSpeechAnalyses({})
    setExpandedSpeechKeys(new Set())
    setLoadingSpeechKeys(new Set())
    setSpeechErrors({})
  }, [])

  useEffect(() => () => {
    for (const controller of speechRequests.current.values()) controller.abort()
    speechRequests.current.clear()
  }, [sessionId])

  useEffect(() => {
    if (!sessionId || !hasCaptions) return
    const request = new AbortController()
    void loadListeningSpeechAnalyses(sessionId, request.signal).then(
      (analyses) => {
        if (!request.signal.aborted && Object.keys(analyses).length > 0) {
          setSpeechAnalyses(current => ({ ...analyses, ...current }))
        }
      },
      () => {},
    )
    return () => request.abort()
  }, [hasCaptions, sessionId])

  const requestSpeechAnalysis = useCallback((index: number, force = false) => {
    if (!sessionId) return
    const sourceText = captionSourceText(index)
    const key = normalizeSpeechSentence(sourceText)
    if (!key) return

    const activeRequest = speechRequests.current.get(key)
    if (activeRequest) {
      if (!force) return
      activeRequest.abort()
    }

    const previousSentences: string[] = []
    for (let cursor = Math.max(0, index - 2); cursor < index; cursor += 1) {
      const text = normalizeSpeechSentence(captionSourceText(cursor))
      if (text) previousSentences.push(text)
    }
    const nextSentences: string[] = []
    for (let cursor = index + 1; cursor <= Math.min(captionCount - 1, index + 2); cursor += 1) {
      const text = normalizeSpeechSentence(captionSourceText(cursor))
      if (text) nextSentences.push(text)
    }

    const controller = new AbortController()
    speechRequests.current.set(key, controller)
    setLoadingSpeechKeys(current => {
      const next = new Set(current)
      next.add(key)
      return next
    })
    setSpeechErrors(current => {
      if (!(key in current)) return current
      const next = { ...current }
      delete next[key]
      return next
    })

    void analyzeListeningSpeech(
      sessionId,
      {
        sentence: sourceText,
        previous_sentences: previousSentences,
        next_sentences: nextSentences,
        language: i18n.language || 'zh',
        force,
      },
      controller.signal,
    ).then(
      (result) => {
        if (controller.signal.aborted) return
        setSpeechAnalyses(current => ({ ...current, [result.key]: result.analysis }))
      },
      (error) => {
        if (controller.signal.aborted) return
        const status = error instanceof ApiError ? error.status : undefined
        const errorKey = status === 503
          ? 'languageLearning.listening.speechAnalysisNoModel'
          : 'languageLearning.listening.speechAnalysisError'
        setSpeechErrors(current => ({ ...current, [key]: errorKey }))
      },
    ).finally(() => {
      if (speechRequests.current.get(key) !== controller) return
      speechRequests.current.delete(key)
      setLoadingSpeechKeys(current => {
        if (!current.has(key)) return current
        const next = new Set(current)
        next.delete(key)
        return next
      })
    })
  }, [captionCount, captionSourceText, i18n.language, sessionId])

  const toggleSpeechAnalysis = useCallback((index: number) => {
    const key = normalizeSpeechSentence(captionSourceText(index))
    if (!key) return
    if (expandedSpeechKeys.has(key)) {
      setExpandedSpeechKeys(current => {
        const next = new Set(current)
        next.delete(key)
        return next
      })
      return
    }
    setExpandedSpeechKeys(current => {
      const next = new Set(current)
      next.add(key)
      return next
    })
    if (!speechAnalyses[key] && !loadingSpeechKeys.has(key)) {
      requestSpeechAnalysis(index, false)
    }
  }, [captionSourceText, expandedSpeechKeys, loadingSpeechKeys, requestSpeechAnalysis, speechAnalyses])

  const reanalyzeSpeech = useCallback((index: number) => {
    const key = normalizeSpeechSentence(captionSourceText(index))
    if (!key) return
    setExpandedSpeechKeys(current => {
      if (current.has(key)) return current
      const next = new Set(current)
      next.add(key)
      return next
    })
    requestSpeechAnalysis(index, true)
  }, [captionSourceText, requestSpeechAnalysis])

  const speechAnalysisProps = useMemo(() => (
    sessionId
      ? {
          analyses: speechAnalyses,
          expanded: expandedSpeechKeys,
          loading: loadingSpeechKeys,
          errors: speechErrors,
          onToggle: toggleSpeechAnalysis,
          onReanalyze: reanalyzeSpeech,
        }
      : undefined
  ), [
    expandedSpeechKeys,
    loadingSpeechKeys,
    reanalyzeSpeech,
    sessionId,
    speechAnalyses,
    speechErrors,
    toggleSpeechAnalysis,
  ])

  return {
    speechAnalysisProps,
    resetSpeechAnalysis,
  }
}
