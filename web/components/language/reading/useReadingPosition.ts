'use client'

import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { notifyReadingChanged, readingApi, type ReadingPosition } from '@/lib/language-reading-api'

const beginning: ReadingPosition = { paragraph_index: null, fraction: 0, progress: 0 }
const clamp = (n: number) => Math.min(1, Math.max(0, n))
const viewportInset = 16

/** Save the source paragraph and the fraction traversed, not a pixel scrollTop. */
export function locateParagraph(view: HTMLElement): ReadingPosition {
  const range = view.scrollHeight - view.clientHeight
  if (range <= 0 || view.scrollTop <= 0) return beginning
  const progress = clamp(view.scrollTop / range)
  const edge = view.getBoundingClientRect().top + viewportInset
  const paragraphs = view.querySelectorAll<HTMLElement>('[data-paragraph]')
  let low = 0
  let high = paragraphs.length
  while (low < high) {
    const mid = (low + high) >> 1
    if (paragraphs[mid].getBoundingClientRect().top <= edge) low = mid + 1
    else high = mid
  }
  if (!low) return { ...beginning, progress }
  const block = paragraphs[low - 1].getBoundingClientRect()
  return {
    paragraph_index: low - 1,
    fraction: clamp((edge - block.top) / Math.max(1, block.height)),
    progress,
  }
}

export function restoreParagraph(view: HTMLElement, position: ReadingPosition) {
  const range = Math.max(0, view.scrollHeight - view.clientHeight)
  const p =
    position.paragraph_index == null
      ? null
      : view.querySelector<HTMLElement>(`[data-paragraph="${position.paragraph_index}"]`)
  if (!p || position.progress === 0 || position.progress === 1) {
    view.scrollTop = range * position.progress
    return
  }
  const rect = p.getBoundingClientRect()
  view.scrollTop +=
    rect.top - view.getBoundingClientRect().top - viewportInset + rect.height * position.fraction
}

export function useReadingPosition(articleId: string, saved?: ReadingPosition | null) {
  const view = useRef<HTMLDivElement>(null)
  const position = useRef(saved ?? beginning)
  const [progress, setProgress] = useState(saved?.progress ?? 0)
  const [failed, setFailed] = useState(false)
  const retry = useRef<() => void>(() => {})

  const currentParagraph = useCallback(() => {
    const element = view.current
    if (!element) return 0
    const edge = element.getBoundingClientRect().top + viewportInset
    return Math.max(
      0,
      Array.from(element.querySelectorAll('[data-paragraph]')).findIndex(
        p => p.getBoundingClientRect().bottom > edge
      )
    )
  }, [])

  useLayoutEffect(() => {
    const element = view.current
    if (!element) return
    const workspace = activeWorkspaceId()
    let timer: number | undefined
    let alive = true
    let opened = false
    let pending = true
    let writing: Promise<void> | null = null

    function flush(): Promise<void> {
      window.clearTimeout(timer)
      if (writing) return writing
      if (!pending) return Promise.resolve()
      pending = false
      writing = readingApi
        .savePosition(articleId, position.current, workspace)
        .then(() => {
          if (!alive) return
          setFailed(false)
          if (!opened) {
            opened = true
            notifyReadingChanged()
          }
        })
        .catch(() => {
          if (alive) setFailed(true)
        })
        .finally(() => {
          writing = null
          if (pending) return flush()
        })
      return writing
    }
    retry.current = () => {
      pending = true
      void flush()
    }
    const scroll = () => {
      position.current = locateParagraph(element)
      setProgress(position.current.progress)
      pending = true
      window.clearTimeout(timer)
      timer = window.setTimeout(flush, 400)
    }
    const onHidden = () => {
      if (document.visibilityState === 'hidden') void flush()
    }
    const beforeSwitch = (event: Event) => {
      const pendingWrites = (event as CustomEvent<{ pending: Promise<void>[] }>).detail?.pending
      pendingWrites?.push(flush())
    }
    restoreParagraph(element, position.current)
    timer = window.setTimeout(flush, 100)
    element.addEventListener('scroll', scroll, { passive: true })
    window.addEventListener('pagehide', flush)
    document.addEventListener('visibilitychange', onHidden)
    window.addEventListener('deeptutor:before-workspace-switch', beforeSwitch)
    return () => {
      alive = false
      element.removeEventListener('scroll', scroll)
      window.removeEventListener('pagehide', flush)
      document.removeEventListener('visibilitychange', onHidden)
      window.removeEventListener('deeptutor:before-workspace-switch', beforeSwitch)
      // A Strict Mode probe or an immediate bounce has no new scroll position.
      if (pending && (opened || position.current !== (saved ?? beginning))) void flush()
      else window.clearTimeout(timer)
    }
  }, [articleId, saved])

  const preservePosition = useCallback(() => {
    if (view.current) restoreParagraph(view.current, position.current)
  }, [])
  return {
    view,
    progress,
    currentParagraph,
    preservePosition,
    failed,
    retry: () => retry.current(),
  }
}
