import { Headphones, Play, Repeat, Repeat1 } from 'lucide-react'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { activeCaptionIndex } from './caption-timing'
import type { CaptionHiddenMode } from './ListeningCaptionList'
import type { ListeningPlayback } from './ListeningPlaybackControls'
import { PLAYBACK_RANGE_MARKERS, type ListeningMedia } from './media'
import styles from './listening.module.css'

export type AudioPrompterConfig = {
  cues: readonly SchemaCaptionCue[]
  textHidden: CaptionHiddenMode
  translations?: Readonly<Record<string, string>>
  loopIndex?: number
  rangeActive?: boolean
}

function extractAudioFormat(name: string): string | null {
  const match = name.match(/\.([a-z0-9]{2,5})$/i)
  return match ? match[1].toUpperCase() : null
}

function stripExtension(name: string): string {
  return name.replace(/\.[a-z0-9]{2,5}$/i, '') || name
}

export function AudioListeningStage({
  media,
  playback,
  prompter,
}: {
  media: ListeningMedia
  playback: ListeningPlayback | null
  prompter?: AudioPrompterConfig
}) {
  const { t } = useTranslation()
  const cues = useMemo(() => prompter?.cues ?? [], [prompter?.cues])
  const hasCaptions = cues.length > 0
  const time = playback?.time ?? 0
  const playing = playback?.playing ?? false

  const activeIndex = useMemo(() => {
    if (!hasCaptions) return -1
    if (prompter?.loopIndex !== undefined) return prompter.loopIndex
    return playback ? activeCaptionIndex(cues, time) : -1
  }, [cues, hasCaptions, playback, prompter?.loopIndex, time])

  const mediaName = 'name' in media ? media.name : ''
  const displayTitle = stripExtension(mediaName)
  const formatBadge = extractAudioFormat(mediaName)
  const isLooping = prompter?.loopIndex !== undefined
  const isRangeActive = Boolean(prompter?.rangeActive)
  const canTogglePlay = Boolean(playback)

  const handleTogglePlay = () => {
    if (!playback) return
    if (playing) playback.controller.pause()
    else playback.controller.play()
  }

  return (
    <div
      className={`${styles.audioStage} relative shrink-0 px-4 py-2.5 text-foreground sm:px-5`}
      data-playing={playing}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            disabled={!canTogglePlay}
            onClick={handleTogglePlay}
            aria-label={t('languageLearning.listening.toggleAudioPlayback')}
            className="group relative grid size-9 shrink-0 place-items-center rounded-lg border border-primary/20 bg-primary/10 text-primary transition-colors hover:bg-primary/15 focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-50"
          >
            {playing ? (
              <span className={styles.audioMiniWave} aria-hidden>
                <span className={styles.audioMiniBar} />
                <span className={styles.audioMiniBar} />
                <span className={styles.audioMiniBar} />
              </span>
            ) : (
              <>
                <Headphones size={17} aria-hidden className="transition-opacity group-hover:opacity-0" />
                <Play size={15} fill="currentColor" aria-hidden className="absolute translate-x-0.5 opacity-0 transition-opacity group-hover:opacity-100" />
              </>
            )}
          </button>

          <div className="flex min-w-0 items-center gap-2">
            <p className="truncate text-sm font-medium text-foreground" title={mediaName}>
              {displayTitle}
            </p>
            {formatBadge && (
              <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-wider text-muted-foreground">
                {formatBadge}
              </span>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {isLooping && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
              <Repeat1 size={12} aria-hidden />
              <span>{t('languageLearning.listening.loopCurrentCaption')}</span>
            </span>
          )}
          {isRangeActive && (
            <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary tabular-nums">
              <Repeat size={11} aria-hidden />
              <span>{`${PLAYBACK_RANGE_MARKERS.start}–${PLAYBACK_RANGE_MARKERS.end}`}</span>
            </span>
          )}
          {hasCaptions && activeIndex >= 0 && (
            <span className="rounded-full border border-border/70 bg-background/80 px-2 py-0.5 font-mono text-xs text-muted-foreground tabular-nums">
              {activeIndex + 1} / {cues.length}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
