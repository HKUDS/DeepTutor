import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import type { CaptionRangeEndpoint } from './CaptionRangeEditor'
import { splitCaptionTranslation } from './caption-file'
import { activeCaptionIndex, captionEndTime, captionRangeTimes } from './caption-timing'
import { formatCueTime, PLAYBACK_RANGE_MARKERS } from './media'
import styles from './listening.module.css'

function progressWithinCue(time: number, start: number, end: number) {
  return Math.max(0, Math.min(1, (time - start) / (end - start)))
}

const timestampClass = 'mt-0.5 inline-flex items-center gap-1 self-start justify-self-start rounded-md bg-muted px-1.5 py-0.5 font-mono text-sm font-medium leading-5 text-foreground tabular-nums'
const CAPTION_EDGE_MARGIN = 12
const FOLLOW_RESUME_MS = 3000
const SCROLL_KEYS = new Set(['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '])

export const ListeningCaptionList = memo(function ListeningCaptionList({
  cues, textHidden, time, playing, readProgressTime, language, duration, loopIndex, onSeek,
  range, pickingRange, pickingSingleEndpoint, onSelectRangeCaption,
}: {
  cues: readonly SchemaCaptionCue[]
  textHidden: boolean
  time?: number
  playing?: boolean
  readProgressTime?: () => number
  language?: string
  duration: number
  loopIndex?: number
  onSeek?: (seconds: number) => void
  range?: { firstIndex: number | null; lastIndex: number | null } | null
  pickingRange?: CaptionRangeEndpoint | null
  pickingSingleEndpoint?: boolean
  onSelectRangeCaption?: (index: number) => void
}) {
  const { t } = useTranslation()
  const captionTextId = useId()
  const listRef = useRef<HTMLOListElement>(null)
  const progressRef = useRef<HTMLSpanElement>(null)
  const scrollTargetRef = useRef<number | null>(null)
  const returnToCaptionRef = useRef(false)
  const [followPaused, setFollowPaused] = useState(false)
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null)
  const activeHoverIndex = pickingRange ? hoveredIndex : null
  const firstIndex = range?.firstIndex ?? null
  const lastIndex = range?.lastIndex ?? null
  const editingRange = Boolean(onSelectRangeCaption)
  const activeIndex = loopIndex ?? (time === undefined ? -1 : activeCaptionIndex(cues, time))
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

  useLayoutEffect(() => {
    const list = listRef.current
    if (!editingRange || !list || scrollTargetRef.current === null) return
    scrollTargetRef.current = null
    list.scrollTo({ top: list.scrollTop, behavior: 'instant' })
  }, [editingRange])

  useEffect(() => {
    const list = listRef.current
    if (!list) return

    let resumeTimer: number | undefined
    let previousScrollTop = list.scrollTop

    const pauseFollow = () => {
      if (list.scrollHeight <= list.clientHeight) return

      if (scrollTargetRef.current !== null) {
        scrollTargetRef.current = null
        list.scrollTo({ top: list.scrollTop, behavior: 'instant' })
      }
      returnToCaptionRef.current = true
      setFollowPaused(true)
      window.clearTimeout(resumeTimer)
      resumeTimer = window.setTimeout(() => setFollowPaused(false), FOLLOW_RESUME_MS)
    }

    const onScroll = () => {
      const previous = previousScrollTop
      const top = list.scrollTop
      previousScrollTop = top
      if (top === previous) return

      const target = scrollTargetRef.current
      // Native smooth scrolling also emits scroll events. Ignore movement toward its target.
      if (target !== null && top >= Math.min(previous, target) - 1 && top <= Math.max(previous, target) + 1) {
        if (Math.abs(top - target) < 1) scrollTargetRef.current = null
        return
      }
      pauseFollow()
    }

    const onWheel = (event: WheelEvent) => {
      if (event.deltaY !== 0 && !event.ctrlKey) pauseFollow()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
      if (SCROLL_KEYS.has(event.key) && (event.key !== ' ' || event.target === list)) pauseFollow()
    }
    const onPointerDown = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse' || event.button !== 0 || event.target !== list) return
      const contentLeft = list.getBoundingClientRect().left + list.clientLeft
      if (event.clientX < contentLeft || event.clientX >= contentLeft + list.clientWidth) pauseFollow()
    }

    list.addEventListener('scroll', onScroll, { passive: true })
    list.addEventListener('wheel', onWheel, { passive: true })
    list.addEventListener('touchmove', pauseFollow, { passive: true })
    list.addEventListener('keydown', onKeyDown)
    list.addEventListener('pointerdown', onPointerDown)
    return () => {
      window.clearTimeout(resumeTimer)
      list.removeEventListener('scroll', onScroll)
      list.removeEventListener('wheel', onWheel)
      list.removeEventListener('touchmove', pauseFollow)
      list.removeEventListener('keydown', onKeyDown)
      list.removeEventListener('pointerdown', onPointerDown)
    }
  }, [])

  useEffect(() => {
    const list = listRef.current
    const row = list?.children[activeIndex]
    if (editingRange || followPaused || !list || !row) return

    const returnToCaption = returnToCaptionRef.current
    returnToCaptionRef.current = false

    const viewportHeight = list.clientHeight
    const maxScrollTop = list.scrollHeight - viewportHeight
    if (viewportHeight === 0 || maxScrollTop <= 0) return

    const rowRect = row.getBoundingClientRect()
    const rowTop = rowRect.top - list.getBoundingClientRect().top - list.clientTop
    const rowBottom = rowTop + rowRect.height
    const edgeMargin = Math.max(0, Math.min(CAPTION_EDGE_MARGIN, (viewportHeight - rowRect.height) / 2))
    if (!returnToCaption && rowTop >= edgeMargin && rowBottom <= viewportHeight - edgeMargin) return

    const targetTop = Math.max(0, list.scrollTop + rowTop)
    if (Math.abs(targetTop - list.scrollTop) < 1) return

    // Allow the last cues to reach the top when the remaining content is short.
    if (targetTop > maxScrollTop) {
      const tail = Number.parseFloat(list.style.getPropertyValue('--caption-scroll-tail')) || 0
      list.style.setProperty('--caption-scroll-tail', `${tail + Math.ceil(targetTop - maxScrollTop)}px`)
    }

    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    scrollTargetRef.current = targetTop
    list.scrollTo({ top: targetTop, behavior: reduceMotion ? 'instant' : 'smooth' })
  }, [activeIndex, editingRange, followPaused, rows])

  const previewRange = useMemo(() => {
    if (!pickingRange || activeHoverIndex === null) return null
    if (pickingRange === 'end' && firstIndex !== null) {
      return {
        start: Math.min(firstIndex, activeHoverIndex),
        end: Math.max(firstIndex, activeHoverIndex),
      }
    }
    if (pickingRange === 'start' && pickingSingleEndpoint && lastIndex !== null) {
      return {
        start: Math.min(activeHoverIndex, lastIndex),
        end: Math.max(activeHoverIndex, lastIndex),
      }
    }
    return { start: activeHoverIndex, end: activeHoverIndex }
  }, [pickingRange, activeHoverIndex, firstIndex, lastIndex, pickingSingleEndpoint])

  const captionItems = useMemo(() => rows.map(({ start_seconds: start, text, timestamp, bilingual }, index) => {
    const playable = start >= 0 && (duration === 0 || start < duration)
    const inRange = firstIndex !== null && lastIndex !== null && firstIndex <= index && index <= lastIndex
    const inPreview = previewRange !== null && previewRange.start <= index && index <= previewRange.end
    const markers = [index === firstIndex ? PLAYBACK_RANGE_MARKERS.start : null, index === lastIndex ? PLAYBACK_RANGE_MARKERS.end : null].filter(Boolean).join('–')
    const captionTime = <>{markers && <span className="text-primary">{markers}</span>}{timestamp}</>
    const contentId = `${captionTextId}-${index}`
    const pickDisabled = !playable || (
      pickingRange === 'end' && firstIndex !== null &&
      !captionRangeTimes(cues, { firstIndex: Math.min(firstIndex, index), lastIndex: Math.max(firstIndex, index) }, duration)
    ) || (
      pickingRange === 'start' && Boolean(pickingSingleEndpoint) && lastIndex !== null &&
      !captionRangeTimes(cues, { firstIndex: Math.min(index, lastIndex), lastIndex: Math.max(index, lastIndex) }, duration)
    )
    const showHoverBadge = Boolean(pickingRange && onSelectRangeCaption && activeHoverIndex === index && !pickDisabled)
    return (
      <li
        key={index}
        aria-current={index === activeIndex || undefined}
        data-in-range={inRange && index !== activeIndex || undefined}
        data-preview-range={inPreview || undefined}
        className="relative -mx-2 grid grid-cols-[minmax(3.75rem,max-content)_minmax(0,1fr)] gap-3 px-2 py-3.5 text-lg leading-7 transition-colors aria-[current=true]:bg-primary/10 data-[in-range=true]:bg-primary/5 data-[preview-range=true]:bg-primary/10"
      >
        {index === activeIndex && showProgress && <span ref={progressRef} className={styles.captionProgress} aria-hidden="true" />}
        {onSeek && playable && !pickingRange ? (
          <button
            type="button"
            aria-label={`${t('navigation.jumpTo')} ${timestamp}`}
            className={`${timestampClass} hover:bg-primary/15 hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring`}
            onClick={() => onSeek(start)}
          >
            {captionTime}
          </button>
        ) : (
          <span className={timestampClass}>{captionTime}</span>
        )}
        <span
          id={contentId}
          aria-hidden={textHidden || undefined}
          className={`whitespace-pre-line break-words${textHidden ? ' select-none blur-[5px]' : ''}`}
        >
          {bilingual?.original ?? text}
          {bilingual && (
            <i className="mt-2 block text-base italic leading-6 text-muted-foreground">
              {bilingual.translation}
            </i>
          )}
        </span>
        {pickingRange && onSelectRangeCaption && (
          <button
            type="button"
            aria-label={`${PLAYBACK_RANGE_MARKERS[pickingRange]} · ${timestamp}`}
            aria-describedby={textHidden ? undefined : contentId}
            disabled={pickDisabled}
            className="absolute inset-0 rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
            onMouseEnter={() => setHoveredIndex(index)}
            onFocus={() => setHoveredIndex(index)}
            onBlur={() => setHoveredIndex(current => current === index ? null : current)}
            onClick={() => {
              setHoveredIndex(null)
              onSelectRangeCaption(index)
            }}
          />
        )}
        {showHoverBadge && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute right-2 top-2 rounded bg-primary px-1.5 py-0.5 text-xs font-medium leading-4 text-primary-foreground shadow-sm"
          >
            {t(pickingRange === 'start' ? 'languageLearning.listening.setRangeStart' : 'languageLearning.listening.setRangeEnd')}
          </span>
        )}
      </li>
    )
  }), [rows, cues, activeIndex, showProgress, duration, onSeek, textHidden, t, captionTextId, firstIndex, lastIndex, previewRange, activeHoverIndex, pickingRange, pickingSingleEndpoint, onSelectRangeCaption])

  return (
    <ol
      ref={listRef}
      className={`${styles.captions} divide-y divide-border overflow-y-auto rounded-b-2xl px-4 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring`}
      lang={language}
      tabIndex={0}
      style={{ '--caption-progress': progress } as CSSProperties}
      onMouseLeave={() => setHoveredIndex(null)}
    >
      {captionItems}
    </ol>
  )
})
