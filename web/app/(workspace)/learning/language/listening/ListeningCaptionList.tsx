import { ChevronDown, ChevronUp, Loader2, Sparkles } from 'lucide-react'
import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/shared/ui/Tooltip'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import type { CaptionRangeEndpoint } from './CaptionRangeEditor'
import { AnnotatedSpeechLine, SpeechAnalysisCard } from './SpeechAnalysisCard'
import { splitCaptionTranslation } from './caption-file'
import { activeCaptionIndex, captionEndTime, captionRangeTimes } from './caption-timing'
import { formatCueTime, normalizeSpeechSentence, PLAYBACK_RANGE_MARKERS, type ListeningSpeechAnalysis } from './media'
import styles from './listening.module.css'

function progressWithinCue(time: number, start: number, end: number) {
  return Math.max(0, Math.min(1, (time - start) / (end - start)))
}

const timestampClass = 'mt-0.5 inline-flex items-center gap-1 self-start justify-self-start rounded-md bg-muted px-1.5 py-0.5 font-mono text-sm font-medium leading-5 text-foreground tabular-nums'
const CAPTION_EDGE_MARGIN = 12
const FOLLOW_RESUME_MS = 3000
const SCROLL_KEYS = new Set(['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '])

export type CaptionHiddenMode = 'none' | 'original' | 'translation' | 'all'

export type ListeningCaptionSpeechAnalysis = {
  analyses: Readonly<Record<string, ListeningSpeechAnalysis>>
  expanded: ReadonlySet<string>
  loading: ReadonlySet<string>
  errors: Readonly<Record<string, string>>
  onToggle: (index: number) => void
  onReanalyze: (index: number) => void
}

export const ListeningCaptionList = memo(function ListeningCaptionList({
  cues, textHidden, time, playing, readProgressTime, language, duration, loopIndex, onSeek,
  range, pickingRange, pickingSingleEndpoint, onSelectRangeCaption, speechAnalysis,
  translations,
}: {
  cues: readonly SchemaCaptionCue[]
  textHidden: boolean | CaptionHiddenMode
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
  speechAnalysis?: ListeningCaptionSpeechAnalysis
  translations?: Readonly<Record<string, string>>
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
  const hideOriginal = textHidden === true || textHidden === 'all' || textHidden === 'original'
  const hideTranslation = textHidden === true || textHidden === 'all' || textHidden === 'translation'
  const hideAll = hideOriginal && hideTranslation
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
  const rows = useMemo(() => cues.map(cue => {
    const bilingual = splitCaptionTranslation(cue.text)
    const sourceText = bilingual?.original ?? cue.text
    return {
      ...cue,
      timestamp: formatCueTime(cue.start_seconds),
      bilingual,
      speechKey: normalizeSpeechSentence(sourceText),
    }
  }), [cues])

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

  const captionItems = useMemo(() => rows.map(({ start_seconds: start, text, timestamp, bilingual, speechKey }, index) => {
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
    const canAnalyze = Boolean(speechAnalysis && !hideOriginal && !pickingRange && speechKey)
    const analysis = canAnalyze ? speechAnalysis?.analyses[speechKey] : undefined
    const isExpanded = canAnalyze && Boolean(speechAnalysis?.expanded.has(speechKey))
    const isLoading = canAnalyze && Boolean(speechAnalysis?.loading.has(speechKey))
    const analysisError = canAnalyze ? speechAnalysis?.errors[speechKey] : undefined
    const isActive = index === activeIndex
    const translationText = bilingual?.translation ?? translations?.[speechKey]
    const alwaysShowTrigger = isActive || isExpanded || isLoading || Boolean(analysis)
    const analyzeLabel = isExpanded
      ? t('languageLearning.listening.hideSpeechAnalysis')
      : analysis
        ? t('languageLearning.listening.showSpeechAnalysis')
        : t('languageLearning.listening.analyzeSpeech')
    const blurClass = pickingRange
      ? 'select-none blur-[5px]'
      : 'select-none blur-[5px] transition-[filter] duration-150 group-hover/caption:blur-none'
    return (
      <li
        key={index}
        aria-current={isActive || undefined}
        data-in-range={inRange && !isActive || undefined}
        data-preview-range={inPreview || undefined}
        className="group/caption relative -mx-2 grid grid-cols-[minmax(3.75rem,max-content)_minmax(0,1fr)] gap-3 px-2 py-3.5 text-lg leading-7 transition-colors aria-[current=true]:bg-primary/10 data-[in-range=true]:bg-primary/5 data-[preview-range=true]:bg-primary/10"
      >
        {isActive && showProgress && <span ref={progressRef} className={styles.captionProgress} aria-hidden="true" />}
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
        <div className="min-w-0">
          <div className="flex items-start justify-between gap-2">
            <span
              id={contentId}
              aria-hidden={hideAll || undefined}
              className={`min-w-0 flex-1 whitespace-pre-line break-words${hideAll ? ` ${blurClass}` : ''}`}
            >
              <span
                aria-hidden={(hideOriginal && !hideAll) || undefined}
                className={hideOriginal && !hideAll ? blurClass : undefined}
              >
                {analysis && !hideOriginal
                  ? <AnnotatedSpeechLine text={analysis.annotated_text} />
                  : (bilingual?.original ?? text)}
              </span>
              {translationText && (
                <i
                  aria-hidden={(hideTranslation && !hideAll) || undefined}
                  className={`mt-2 block text-base italic leading-6 text-muted-foreground${hideTranslation && !hideAll ? ` ${blurClass}` : ''}`}
                >
                  {translationText}
                </i>
              )}
            </span>
            {canAnalyze && speechAnalysis && (
              <Tooltip label={analyzeLabel}>
                <button
                  type="button"
                  aria-label={`${analyzeLabel} · ${timestamp}`}
                  aria-expanded={isExpanded}
                  onClick={() => speechAnalysis.onToggle(index)}
                  className={`mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-md transition-opacity focus-visible:opacity-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring ${
                    isExpanded || analysis
                      ? 'bg-primary/10 text-primary hover:bg-primary/15'
                      : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                  } ${alwaysShowTrigger ? 'opacity-100' : 'opacity-0 group-hover/caption:opacity-100 group-focus-within/caption:opacity-100'}`}
                >
                  {isLoading ? (
                    <Loader2 size={14} aria-hidden className="animate-spin" />
                  ) : analysis ? (
                    isExpanded ? <ChevronUp size={15} aria-hidden /> : <ChevronDown size={15} aria-hidden />
                  ) : (
                    <Sparkles size={14} aria-hidden />
                  )}
                </button>
              </Tooltip>
            )}
          </div>
          {isExpanded && speechAnalysis && (
            <SpeechAnalysisCard
              analysis={analysis}
              loading={isLoading}
              error={analysisError}
              onReanalyze={() => speechAnalysis.onReanalyze(index)}
              onCollapse={() => speechAnalysis.onToggle(index)}
            />
          )}
        </div>
        {pickingRange && onSelectRangeCaption && (
          <button
            type="button"
            aria-label={`${PLAYBACK_RANGE_MARKERS[pickingRange]} · ${timestamp}`}
            aria-describedby={hideAll ? undefined : contentId}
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
  }), [rows, cues, activeIndex, showProgress, duration, onSeek, hideOriginal, hideTranslation, hideAll, t, captionTextId, firstIndex, lastIndex, previewRange, activeHoverIndex, pickingRange, pickingSingleEndpoint, onSelectRangeCaption, speechAnalysis, translations])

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
