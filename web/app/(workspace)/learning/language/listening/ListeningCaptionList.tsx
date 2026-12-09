import { memo, useEffect, useLayoutEffect, useMemo, useRef, type CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { splitCaptionTranslation } from './caption-file'
import { formatCueTime } from './media'
import styles from './listening.module.css'

function captionEndTime(cues: readonly SchemaCaptionCue[], index: number) {
  return cues[index].end_seconds ?? cues[index + 1]?.start_seconds
}

function activeCaptionIndex(cues: readonly SchemaCaptionCue[], time: number) {
  for (let index = cues.length - 1; index >= 0; index -= 1) {
    const cue = cues[index]
    const end = captionEndTime(cues, index) ?? Infinity
    if (cue.start_seconds <= time && time < end) return index
  }
  return -1
}

function progressWithinCue(time: number, start: number, end: number) {
  return Math.max(0, Math.min(1, (time - start) / (end - start)))
}

const timestampClass = 'mt-0.5 self-start justify-self-start rounded-md bg-muted px-1.5 py-0.5 font-mono text-sm font-medium leading-5 text-foreground tabular-nums'
const CAPTION_EDGE_MARGIN = 12

export const ListeningCaptionList = memo(function ListeningCaptionList({ cues, time, playing, readProgressTime, language, duration, onSeek }: {
  cues: readonly SchemaCaptionCue[]
  time?: number
  playing?: boolean
  readProgressTime?: () => number
  language?: string
  duration: number
  onSeek?: (seconds: number) => void
}) {
  const { t } = useTranslation()
  const listRef = useRef<HTMLOListElement>(null)
  const progressRef = useRef<HTMLSpanElement>(null)
  const activeIndex = time === undefined ? -1 : activeCaptionIndex(cues, time)
  const start = cues[activeIndex]?.start_seconds
  const end = activeIndex < 0 ? 0 : captionEndTime(cues, activeIndex) ?? duration
  const progress = time !== undefined && start !== undefined && end > start
    ? progressWithinCue(time, start, end)
    : undefined
  const showProgress = progress !== undefined
  const rows = useMemo(() => cues.map(cue => ({
    ...cue,
    timestamp: formatCueTime(cue.start_seconds),
    bilingual: splitCaptionTranslation(cue.text),
  })), [cues])

  useLayoutEffect(() => {
    const bar = progressRef.current
    if (!bar || !playing || !readProgressTime || start === undefined || end <= start) return

    let frame: number
    const draw = () => {
      bar.style.setProperty('--caption-progress', String(progressWithinCue(readProgressTime(), start, end)))
      frame = window.requestAnimationFrame(draw)
    }
    draw()
    return () => {
      window.cancelAnimationFrame(frame)
      bar.style.removeProperty('--caption-progress')
    }
  }, [activeIndex, start, end, playing, readProgressTime])

  useLayoutEffect(() => {
    const list = listRef.current
    return () => { list?.style.removeProperty('--caption-scroll-tail') }
  }, [cues])

  useEffect(() => {
    const list = listRef.current
    const row = list?.children[activeIndex]
    if (!list || !row) return

    const viewportHeight = list.clientHeight
    const maxScrollTop = list.scrollHeight - viewportHeight
    if (viewportHeight === 0 || maxScrollTop <= 0) return

    const rowRect = row.getBoundingClientRect()
    const rowTop = rowRect.top - list.getBoundingClientRect().top - list.clientTop
    const rowBottom = rowTop + rowRect.height
    const edgeMargin = Math.max(0, Math.min(CAPTION_EDGE_MARGIN, (viewportHeight - rowRect.height) / 2))
    if (rowTop >= edgeMargin && rowBottom <= viewportHeight - edgeMargin) return

    const targetTop = Math.max(0, list.scrollTop + rowTop)
    if (Math.abs(targetTop - list.scrollTop) < 1) return

    // Allow the last cues to reach the top when the remaining content is short.
    if (targetTop > maxScrollTop) {
      const tail = Number.parseFloat(list.style.getPropertyValue('--caption-scroll-tail')) || 0
      list.style.setProperty('--caption-scroll-tail', `${tail + Math.ceil(targetTop - maxScrollTop)}px`)
    }

    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    list.scrollTo({ top: targetTop, behavior: reduceMotion ? 'instant' : 'smooth' })
  }, [activeIndex, rows])

  const captionItems = useMemo(() => rows.map(({ start_seconds: start, text, timestamp, bilingual }, index) => (
    <li
      key={index}
      aria-current={index === activeIndex || undefined}
      className="relative -mx-2 grid grid-cols-[minmax(3.75rem,max-content)_minmax(0,1fr)] gap-3 px-2 py-3.5 text-lg leading-7 aria-[current=true]:bg-primary/10"
    >
      {index === activeIndex && showProgress && <span ref={progressRef} className={styles.captionProgress} aria-hidden="true" />}
      {onSeek && (duration === 0 || start < duration) ? (
        <button
          type="button"
          aria-label={`${t('navigation.jumpTo')} ${timestamp}`}
          className={`${timestampClass} hover:bg-primary/15 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring`}
          onClick={() => onSeek(start)}
        >
          {timestamp}
        </button>
      ) : (
        <span className={timestampClass}>{timestamp}</span>
      )}
      <span className="whitespace-pre-line break-words">
        {bilingual?.original ?? text}
        {bilingual && (
          <i className="mt-2 block text-base italic leading-6 text-muted-foreground">
            {bilingual.translation}
          </i>
        )}
      </span>
    </li>
  )), [rows, activeIndex, showProgress, duration, onSeek, t])

  return (
    <ol
      ref={listRef}
      className={`${styles.captions} divide-y divide-border overflow-y-auto rounded-b-2xl px-4 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring`}
      lang={language}
      tabIndex={0}
      style={{ '--caption-progress': progress } as CSSProperties}
    >
      {captionItems}
    </ol>
  )
})
