'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  readingApi,
  type ReadingWorkspace,
  type TranslationProgress,
} from '@/lib/language-reading-api'

type Phase = TranslationProgress['status'] | 'idle' | 'connecting' | 'disconnected'

export function useArticleTranslation(data: ReadingWorkspace, currentParagraph: () => number) {
  const articleId = data.article.article_id
  const saved = data.translation_progress
  const full = data.immersive_translation
  const [visible, setVisible] = useState(!!saved)
  const [phase, setPhase] = useState<Phase>(full ? 'done' : (saved?.status ?? 'idle'))
  const [byIndex, setByIndex] = useState(
    () => new Map((full?.paragraphs ?? saved?.paragraphs ?? []).map(p => [p.index, p.translation]))
  )
  const [cancelling, setCancelling] = useState(false)
  const [cancelFailed, setCancelFailed] = useState(false)
  const request = useRef<AbortController | null>(null)
  const jobId = useRef(saved?.job_id)
  const cancelPending = useRef(false)

  const merge = useCallback((event: TranslationProgress) => {
    jobId.current = event.job_id
    if (event.paragraphs.length)
      setByIndex(previous => {
        const next = new Map(previous)
        for (const p of event.paragraphs) next.set(p.index, p.translation)
        return next
      })
    setPhase(event.status)
    if (event.status !== 'running') setCancelFailed(false)
  }, [])

  const connect = useCallback(
    (start: number | null) => {
      if (request.current) return
      const controller = new AbortController()
      request.current = controller
      const signal = controller.signal
      setCancelFailed(false)
      if (start != null) setPhase('connecting')
      void readingApi
        .streamTranslation(
          articleId,
          start,
          event => {
            if (!signal.aborted) merge(event)
          },
          signal
        )
        .catch(() => {
          if (!signal.aborted) setPhase(jobId.current ? 'disconnected' : 'failed')
        })
        .finally(() => {
          if (request.current === controller) request.current = null
        })
    },
    [articleId, merge]
  )

  useEffect(() => {
    // Attach only, never start a paid job as a side effect of opening a page.
    if (saved?.status === 'running' && !full) connect(null)
    return () => {
      request.current?.abort()
      request.current = null
    }
  }, [connect, saved, full])

  useEffect(() => {
    if (phase !== 'disconnected') return
    const resume = () => {
      if (document.visibilityState === 'visible' && !request.current) connect(null)
    }
    window.addEventListener('focus', resume)
    document.addEventListener('visibilitychange', resume)
    return () => {
      window.removeEventListener('focus', resume)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [phase, connect])

  const resume = () => {
    setVisible(true)
    connect(currentParagraph())
  }
  const toggle = () => {
    if (!visible && phase === 'idle') resume()
    else setVisible(v => !v)
  }

  async function cancel() {
    if (!jobId.current || cancelPending.current) return
    const id = jobId.current
    cancelPending.current = true
    setCancelling(true)
    setCancelFailed(false)
    try {
      const snapshot = await readingApi.cancelTranslation(articleId, id)
      if (jobId.current === id) {
        request.current?.abort()
        request.current = null
        merge(snapshot)
        if (snapshot.status === 'running') connect(null)
      }
    } catch {
      setCancelFailed(true)
    } finally {
      cancelPending.current = false
      setCancelling(false)
    }
  }
  return { visible, phase, byIndex, toggle, cancel, cancelling, cancelFailed, resume }
}
