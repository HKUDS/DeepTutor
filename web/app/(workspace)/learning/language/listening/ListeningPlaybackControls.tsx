import { Check, ChevronUp, Pause, Play, RotateCcw, RotateCw, Volume1, Volume2, VolumeX } from 'lucide-react'
import { useId, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/shared/ui/Tooltip'
import type { PlayerController } from '@/lib/video-player-controller'
import { Button } from '@/shared/ui/Button'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { CaptionNavigation, type CaptionNavigationConfig } from './CaptionNavigation'
import { formatCueTime } from './media'
import styles from './listening.module.css'

export type ListeningPlayerController = PlayerController & {
  progressTime?: () => number
}

export type ReportListeningPlayback = (controller: ListeningPlayerController, playing: boolean, rates: readonly number[], ended: boolean) => void

export type ListeningPlayback = {
  controller: ListeningPlayerController
  time: number
  duration: number
  playing: boolean
  ended: boolean
  rate: number
  rates: readonly number[]
}

export type ListeningVolumeControl = {
  volume: number
  muted: boolean
  onVolumeChange: (volume: number) => void
  onToggleMute: () => void
}

const SKIP_SECONDS = 5
const controlClass = 'grid size-10 place-items-center focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-40'
const skipClass = `${controlClass} relative rounded-lg text-muted-foreground enabled:hover:bg-muted enabled:hover:text-foreground`

function PlaybackRateMenu({ rate, rates, onSelect }: {
  rate: number
  rates: readonly number[]
  onSelect: (rate: number) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const id = useId()
  const disabled = rates.length < 2
  const visible = open && !disabled
  const rootRef = useMenuPopover<HTMLDivElement>(visible, setOpen, 'menuitemradio')
  const triggerRef = useRef<HTMLButtonElement>(null)
  const label = t('Playback speed')
  const options = rates.includes(rate) ? rates : [...rates, rate]

  return (
    <div
      ref={rootRef}
      className="relative max-w-full justify-self-end"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <Button
        ref={triggerRef}
        variant="secondary"
        size="sm"
        className="max-w-full gap-1.5 px-2 tabular-nums"
        aria-label={`${label} ${rate}×`}
        aria-haspopup="menu"
        aria-expanded={visible}
        aria-controls={visible ? id : undefined}
        disabled={disabled}
        onClick={() => setOpen(value => !value)}
      >
        {rate}×
        <ChevronUp size={13} aria-hidden className="shrink-0" />
      </Button>
      {visible && (
        <div id={id} role="menu" aria-label={label} className={`dt-popover ${styles.playbackRateMenu}`}>
          {options.map(value => (
            <button
              key={value}
              type="button"
              role="menuitemradio"
              aria-checked={value === rate}
              tabIndex={-1}
              className="dt-menu-item tabular-nums"
              onClick={() => {
                onSelect(value)
                setOpen(false)
                triggerRef.current?.focus()
              }}
            >
              <span className="flex-1">{value}×</span>
              {value === rate && <Check size={14} aria-hidden />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function VolumeMenu({ control }: { control: ListeningVolumeControl }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const id = useId()
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  const effectiveVolume = control.muted ? 0 : control.volume
  const percentage = Math.round(effectiveVolume * 100)
  const VolumeIcon = effectiveVolume <= 0 ? VolumeX : effectiveVolume < 0.5 ? Volume1 : Volume2
  const volumeLabel = t('languageLearning.listening.volume')

  return (
    <div
      ref={rootRef}
      className="relative"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <Button
        variant="ghost"
        size="sm"
        className="w-9 px-0"
        aria-label={`${volumeLabel} ${percentage}%`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(value => !value)}
      >
        <VolumeIcon size={17} aria-hidden />
      </Button>
      {open && (
        <div
          id={id}
          role="dialog"
          aria-label={volumeLabel}
          className={`dt-popover ${styles.volumePopover} flex items-center gap-2.5`}
        >
          <Button
            variant="ghost"
            size="sm"
            className="size-8 shrink-0 px-0"
            aria-label={control.muted || control.volume === 0
              ? t('languageLearning.listening.unmute')
              : t('languageLearning.listening.mute')}
            onClick={control.onToggleMute}
          >
            <VolumeIcon size={16} aria-hidden />
          </Button>
          <input
            type="range"
            aria-label={volumeLabel}
            aria-valuetext={`${percentage}%`}
            min={0}
            max={1}
            step={0.05}
            value={effectiveVolume}
            onChange={event => control.onVolumeChange(event.currentTarget.valueAsNumber)}
            style={{ '--playback-progress': `${percentage}%` } as CSSProperties}
            className={`${styles.playbackProgress} block h-5 w-24 cursor-pointer appearance-none rounded-md bg-transparent focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring`}
          />
          <span className="w-8 shrink-0 text-right font-mono text-xs text-muted-foreground tabular-nums">
            {percentage}%
          </span>
        </div>
      )}
    </div>
  )
}

export function ListeningPlaybackControls({ playback, onSeek, trailingAction, captionNavigation, volumeControl }: {
  playback: ListeningPlayback | null
  onSeek: (time: number) => void
  trailingAction?: ReactNode
  captionNavigation?: CaptionNavigationConfig
  volumeControl?: ListeningVolumeControl
}) {
  const { t } = useTranslation()
  const [scrubTime, setScrubTime] = useState<number | null>(null)
  const { time = 0, duration = 0, playing = false, rate = 1, rates = [] } = playback ?? {}
  const position = Math.min(scrubTime ?? time, duration || Infinity)
  const elapsed = formatCueTime(position)
  const total = duration ? formatCueTime(duration) : '–:––'
  const progress = duration ? position / duration * 100 : 0
  const playLabel = playing ? t('Pause') : t('Play')
  const backLabel = t('languageLearning.listening.skipBack')
  const forwardLabel = t('languageLearning.listening.skipForward')
  const rowLayout = captionNavigation ? styles.playbackRowWithCaptionNavigation
    : trailingAction ? styles.playbackRowWithAction : styles.playbackRow

  function seek(seconds: number) {
    if (duration > 0) onSeek(Math.max(0, Math.min(seconds, duration)))
  }

  return (
    <div
      role="group"
      aria-label={t('languageLearning.listening.playbackControls')}
      className={`${styles.playbackControls} shrink-0 space-y-1 border-t border-border bg-card px-4 pb-3 pt-1`}
    >
      <input
        type="range"
        aria-label={t('languageLearning.listening.playbackPosition')}
        aria-valuetext={elapsed}
        min={0}
        max={duration || 1}
        step="any"
        value={duration ? position : 0}
        disabled={!duration}
        onPointerDown={event => {
          if (event.button !== 0) return
          event.currentTarget.setPointerCapture(event.pointerId)
          setScrubTime(position)
        }}
        onPointerUp={event => {
          if (scrubTime !== null) seek(event.currentTarget.valueAsNumber)
          setScrubTime(null)
        }}
        onPointerCancel={() => setScrubTime(null)}
        onLostPointerCapture={() => setScrubTime(null)}
        onChange={event => {
          const next = event.currentTarget.valueAsNumber
          if (scrubTime === null) seek(next)
          else setScrubTime(next)
        }}
        style={{ '--playback-progress': `${progress}%` } as CSSProperties}
        className={`${styles.playbackProgress} block h-6 w-full cursor-pointer appearance-none rounded-md bg-transparent focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring disabled:cursor-default disabled:opacity-40`}
      />
      <div className={`${rowLayout} grid items-center gap-2`}>
        <div className={`${styles.playbackPositionControls} flex min-w-0 items-center justify-between gap-1`}>
          <p className={`${styles.playbackTime} min-w-0 text-sm tabular-nums text-muted-foreground`}>
            <span className="font-semibold text-foreground">{elapsed}</span>
            <span className="whitespace-nowrap">
              <span className={styles.timeSeparator} aria-hidden>/ </span>
              {total}
            </span>
          </p>
        </div>
        <div className={`${styles.playbackTransport} flex items-center gap-1`}>
          <CaptionNavigation navigation={captionNavigation}>
            <Tooltip label={backLabel}>
              <button
                type="button"
                aria-label={backLabel}
                disabled={!duration || time <= 0}
                onClick={() => seek(time - SKIP_SECONDS)}
                className={skipClass}
              >
                <RotateCcw size={23} strokeWidth={1.6} aria-hidden />
                <span aria-hidden className="absolute text-[10px] font-semibold">{SKIP_SECONDS}</span>
              </button>
            </Tooltip>
            <Tooltip label={playLabel}>
              <button
                type="button"
                aria-label={playLabel}
                disabled={!playback}
                onClick={() => {
                  if (playing) playback?.controller.pause()
                  else playback?.controller.play()
                }}
                className={`${controlClass} rounded-full bg-primary text-primary-foreground enabled:hover:opacity-85`}
              >
                {playing ? <Pause size={17} fill="currentColor" aria-hidden /> : <Play size={17} fill="currentColor" aria-hidden />}
              </button>
            </Tooltip>
            <Tooltip label={forwardLabel}>
              <button
                type="button"
                aria-label={forwardLabel}
                disabled={!duration || time >= duration}
                onClick={() => seek(time + SKIP_SECONDS)}
                className={skipClass}
              >
                <RotateCw size={23} strokeWidth={1.6} aria-hidden />
                <span aria-hidden className="absolute text-[10px] font-semibold">{SKIP_SECONDS}</span>
              </button>
            </Tooltip>
          </CaptionNavigation>
        </div>
        <div className={`${styles.playbackOptions} flex items-center justify-end gap-1 justify-self-end`}>
          {volumeControl && <VolumeMenu control={volumeControl} />}
          <PlaybackRateMenu rate={rate} rates={rates} onSelect={value => playback?.controller.setPlaybackRate(value)} />
          {trailingAction}
        </div>
      </div>
    </div>
  )
}
