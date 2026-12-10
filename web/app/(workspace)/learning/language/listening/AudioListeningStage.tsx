import { AudioLines, EyeOff, Headphones, Play, Repeat, Repeat1 } from 'lucide-react'
import { useLayoutEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { splitCaptionTranslation } from './caption-file'
import { activeCaptionIndex, captionEndTime } from './caption-timing'
import type { CaptionHiddenMode } from './ListeningCaptionList'
import type { ListeningPlayback } from './ListeningPlaybackControls'
import { normalizeSpeechSentence, PLAYBACK_RANGE_MARKERS, type ListeningMedia } from './media'
import styles from './listening.module.css'

export type AudioPrompterConfig = {
  cues: readonly SchemaCaptionCue[]
  textHidden: CaptionHiddenMode
  translations?: Readonly<Record<string, string>>
  loopIndex?: number
  rangeActive?: boolean
}

const WAVE_BAR_HEIGHTS = [32, 62, 46, 84, 56, 94, 42, 76, 64, 88, 50, 72, 38, 66, 48, 30] as const

function extractAudioFormat(name: string): string | null {
  const match = name.match(/\.([a-z0-9]{2,5})$/i)
  return match ? match[1].toUpperCase() : null
}

function stripExtension(name: string): string {
  return name.replace(/\.[a-z0-9]{2,5}$/i, '') || name
}

function progressWithinCue(time: number, start: number, end: number) {
  return Math.max(0, Math.min(1, (time - start) / (end - start)))
}

function resolveCueContent(
  cue: SchemaCaptionCue | undefined,
  translations?: Readonly<Record<string, string>>,
) {
  if (!cue) return null
  const bilingual = splitCaptionTranslation(cue.text)
  const original = bilingual?.original ?? cue.text
  const speechKey = normalizeSpeechSentence(original)
  const translation = bilingual?.translation ?? translations?.[speechKey] ?? null
  return { original, translation }
}

export function AudioListeningStage({
  media,
  playback,
  prompter,
  onSeek,
}: {
  media: ListeningMedia
  playback: ListeningPlayback | null
  prompter?: AudioPrompterConfig
  onSeek: (time: number) => void
}) {
  const { t } = useTranslation()
  const progressFillRef = useRef<HTMLSpanElement>(null)
  const cues = useMemo(() => prompter?.cues ?? [], [prompter?.cues])
  const hasCaptions = cues.length > 0
  const time = playback?.time ?? 0
  const duration = playback?.duration ?? 0
  const playing = playback?.playing ?? false
  const readProgressTime = playback?.controller.progressTime ?? playback?.controller.currentTime
  const textHidden = prompter?.textHidden ?? 'none'
  const hideOriginal = textHidden === 'all' || textHidden === 'original'
  const hideTranslation = textHidden === 'all' || textHidden === 'translation'
  const blindMode = hideOriginal && hideTranslation

  const activeIndex = useMemo(() => {
    if (!hasCaptions) return -1
    if (prompter?.loopIndex !== undefined) return prompter.loopIndex
    return playback ? activeCaptionIndex(cues, time) : -1
  }, [cues, hasCaptions, playback, prompter?.loopIndex, time])

  const activeCue = activeIndex >= 0 ? cues[activeIndex] : undefined
  const previousCue = activeIndex > 0 ? cues[activeIndex - 1] : undefined
  const nextCue = activeIndex >= 0 && activeIndex + 1 < cues.length ? cues[activeIndex + 1] : undefined

  const activeContent = useMemo(
    () => resolveCueContent(activeCue, prompter?.translations),
    [activeCue, prompter?.translations],
  )
  const previousContent = useMemo(
    () => resolveCueContent(previousCue, prompter?.translations),
    [previousCue, prompter?.translations],
  )
  const nextContent = useMemo(
    () => resolveCueContent(nextCue, prompter?.translations),
    [nextCue, prompter?.translations],
  )

  const cueStart = activeCue?.start_seconds
  const cueEnd = activeIndex < 0 ? 0 : captionEndTime(cues, activeIndex) ?? duration
  const staticCueProgress = cueStart !== undefined && cueEnd > cueStart
    ? progressWithinCue(time, cueStart, cueEnd)
    : 0

  useLayoutEffect(() => {
    const bar = progressFillRef.current
    if (!bar) return
    if (!playing || !readProgressTime || cueStart === undefined || cueEnd <= cueStart) {
      bar.style.transform = `scaleX(${staticCueProgress})`
      return
    }
    let frame = 0
    const draw = () => {
      const value = progressWithinCue(readProgressTime(), cueStart, cueEnd)
      bar.style.transform = `scaleX(${value})`
      frame = window.requestAnimationFrame(draw)
    }
    draw()
    return () => window.cancelAnimationFrame(frame)
  }, [activeIndex, cueEnd, cueStart, playing, readProgressTime, staticCueProgress])

  const mediaName = 'name' in media ? media.name : ''
  const displayTitle = stripExtension(mediaName)
  const formatBadge = extractAudioFormat(mediaName)
  const isLooping = prompter?.loopIndex !== undefined
  const isRangeActive = Boolean(prompter?.rangeActive)
  const canTogglePlay = Boolean(playback)

  const handleStagePlayToggle = () => {
    if (!playback) return
    if (playing) playback.controller.pause()
    else playback.controller.play()
  }

  return (
    <div
      className={`${styles.audioStage} relative flex flex-1 flex-col justify-between overflow-hidden px-5 py-5 text-foreground sm:px-8 sm:py-6`}
      data-playing={playing}
    >
      {/* Top metadata & status pills */}
      <div className="relative z-10 flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span
            className="grid size-8 shrink-0 place-items-center rounded-xl border border-primary/20 bg-primary/10 text-primary"
            aria-hidden
          >
            <Headphones size={16} />
          </span>
          <div className="flex min-w-0 items-center gap-2">
            <p className="truncate text-sm font-medium text-foreground" title={mediaName}>
              {displayTitle}
            </p>
            {formatBadge && (
              <span className="shrink-0 rounded-md border border-border/80 bg-muted/70 px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-wider text-muted-foreground">
                {formatBadge}
              </span>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {isLooping && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
              <Repeat1 size={13} aria-hidden />
              <span>{t('languageLearning.listening.loopCurrentCaption')}</span>
            </span>
          )}
          {isRangeActive && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary tabular-nums">
              <Repeat size={12} aria-hidden />
              <span>{`${PLAYBACK_RANGE_MARKERS.start}–${PLAYBACK_RANGE_MARKERS.end}`}</span>
            </span>
          )}
          {hasCaptions && activeIndex >= 0 && (
            <span className="rounded-full border border-border/70 bg-background/70 px-2.5 py-0.5 font-mono text-xs text-muted-foreground tabular-nums">
              {activeIndex + 1} / {cues.length}
            </span>
          )}
        </div>
      </div>

      {/* Center focal prompter */}
      <div className="relative z-10 my-auto flex flex-col items-center justify-center py-6 text-center">
        {activeContent ? (
          <div className="flex w-full max-w-2xl flex-col items-center gap-4">
            {/* Previous cue whisper */}
            {previousCue && previousContent && !hideOriginal && (
              <button
                type="button"
                onClick={() => onSeek(previousCue.start_seconds)}
                className="max-w-xl truncate rounded-md px-2 py-0.5 text-xs text-muted-foreground/55 transition-colors hover:bg-muted/60 hover:text-muted-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
              >
                {previousContent.original}
              </button>
            )}

            {/* Current focal sentence */}
            <div
              className="group/focus relative w-full rounded-2xl border border-border/60 bg-background/70 px-5 py-5 shadow-xs backdrop-blur-sm transition-colors sm:px-7 sm:py-6"
              data-blind={blindMode || undefined}
            >
              {blindMode && (
                <div className="pointer-events-none absolute inset-0 z-10 flex flex-col items-center justify-center gap-1.5 rounded-2xl transition-opacity duration-200 group-hover/focus:opacity-0">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-card/90 px-3 py-1 text-xs font-medium text-muted-foreground shadow-xs">
                    <EyeOff size={13} aria-hidden />
                    {t('languageLearning.listening.blindListeningHint')}
                  </span>
                </div>
              )}

              <div className={blindMode ? 'blur-[7px] transition-[filter] duration-200 select-none group-hover/focus:blur-none group-hover/focus:select-text' : undefined}>
                <p
                  className={`text-balance text-xl font-semibold leading-relaxed tracking-tight text-foreground sm:text-2xl${
                    hideOriginal && !blindMode
                      ? ' blur-[6px] transition-[filter] duration-200 select-none hover:blur-none hover:select-text'
                      : ''
                  }`}
                >
                  {activeContent.original}
                </p>

                {activeContent.translation && (
                  <p
                    className={`mt-2.5 text-balance text-sm leading-relaxed text-muted-foreground sm:text-base${
                      hideTranslation && !blindMode
                        ? ' blur-[5px] transition-[filter] duration-200 select-none hover:blur-none hover:select-text'
                        : ''
                    }`}
                  >
                    {activeContent.translation}
                  </p>
                )}
              </div>

              {/* Cue progress hairline */}
              <div className="mt-4 h-0.5 w-full overflow-hidden rounded-full bg-border/60" aria-hidden>
                <span
                  ref={progressFillRef}
                  className="block size-full origin-left rounded-full bg-primary/80"
                  style={{ transform: `scaleX(${staticCueProgress})` }}
                />
              </div>
            </div>

            {/* Next cue whisper */}
            {nextCue && nextContent && !hideOriginal && (
              <button
                type="button"
                onClick={() => onSeek(nextCue.start_seconds)}
                className="max-w-xl truncate rounded-md px-2 py-0.5 text-xs text-muted-foreground/50 transition-colors hover:bg-muted/60 hover:text-muted-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
              >
                {nextContent.original}
              </button>
            )}
          </div>
        ) : (
          <div className="flex max-w-md flex-col items-center gap-4">
            <button
              type="button"
              disabled={!canTogglePlay}
              onClick={handleStagePlayToggle}
              aria-label={t('languageLearning.listening.toggleAudioPlayback')}
              className={`${styles.audioDisc} group relative grid size-20 place-items-center rounded-full border border-primary/20 bg-background/85 text-primary shadow-sm transition-transform hover:scale-[1.03] active:scale-[0.98] focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-50`}
              data-playing={playing}
            >
              <span className={styles.audioDiscRing} aria-hidden />
              {playing ? (
                <AudioLines size={28} aria-hidden className="relative z-10" />
              ) : (
                <Play size={26} fill="currentColor" aria-hidden className="relative z-10 translate-x-0.5" />
              )}
            </button>

            <div className="space-y-1.5">
              <p className="text-balance text-base font-semibold text-foreground sm:text-lg">
                {displayTitle}
              </p>
              <p className="text-sm text-muted-foreground">
                {t(
                  hasCaptions
                    ? (playing ? 'languageLearning.listening.audioBetweenCaptions' : 'languageLearning.listening.audioReadyToPlay')
                    : 'languageLearning.listening.audioPrompterEmptyHint',
                )}
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Bottom ambient equalizer */}
      <div className="relative z-10 flex items-center justify-center pt-1" aria-hidden>
        <div className={styles.audioWave} data-playing={playing}>
          {WAVE_BAR_HEIGHTS.map((height, index) => (
            <span
              key={index}
              className={styles.audioWaveBar}
              style={{
                ['--bar-height' as string]: `${height}%`,
                ['--bar-delay' as string]: `${(index % 6) * 0.14}s`,
              }}
            />
          ))}
        </div>
      </div>
    </div>
  )
}
