import { FastForward } from 'lucide-react'
import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { html5PlayerController, WATCHING_PLAYBACK_RATES } from '@/lib/video-player-controller'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import { BilibiliListeningPlayer } from './BilibiliListeningPlayer'
import type { CaptionNavigationConfig } from './CaptionNavigation'
import { ListeningPlaybackControls, type ListeningPlayback, type ListeningPlayerController, type ReportListeningPlayback } from './ListeningPlaybackControls'
import { YouTubeListeningPlayer } from './YouTubeListeningPlayer'
import { VideoSubtitleMask, VideoSubtitleMaskToggle } from './VideoSubtitleMask'
import type { ListeningMedia } from './media'
import styles from './listening.module.css'

const HTML_PLAYBACK_RATES = [0.5, ...WATCHING_PLAYBACK_RATES]
const MEDIA_EVENTS = ['loadedmetadata', 'durationchange', 'timeupdate', 'play', 'pause', 'ended', 'ratechange', 'seeking', 'seeked'] as const

export function ListeningPlayer({ media, url, playback, playbackError, onError, onPlayback, onSeek, onNativeSeek, captionNavigation, gapSkipping }: {
  media: ListeningMedia
  url?: string
  playback: ListeningPlayback | null
  playbackError: boolean
  onError: () => void
  onPlayback: ReportListeningPlayback
  onSeek: (time: number) => void
  onNativeSeek: (controller: ListeningPlayerController, time: number) => void
  captionNavigation?: CaptionNavigationConfig
  gapSkipping: { enabled: boolean; available: boolean; onToggle: () => void }
}) {
  const { t } = useTranslation()
  const [maskEnabled, setMaskEnabled] = useState(false)
  const audio = media.provider === 'audio-link' || (media.provider === 'local' && media.kind === 'audio')
  const maskToggle = !audio && !playbackError && (
    <VideoSubtitleMaskToggle enabled={maskEnabled} onToggle={() => setMaskEnabled(enabled => !enabled)} />
  )
  const skipGapsLabel = t('languageLearning.listening.skipCaptionGaps')

  const attachMedia = useCallback((element: HTMLMediaElement | null) => {
    if (!element) return
    const controller = {
      ...html5PlayerController(element),
      play: () => { void element.play().catch(() => {}) },
    }
    const notifySeek = () => onNativeSeek(controller, element.currentTime)
    const refresh = () => onPlayback(controller, !element.paused && !element.ended, HTML_PLAYBACK_RATES, element.ended)
    element.addEventListener('seeking', notifySeek)
    for (const event of MEDIA_EVENTS) element.addEventListener(event, refresh)
    refresh()
    return () => {
      element.removeEventListener('seeking', notifySeek)
      for (const event of MEDIA_EVENTS) element.removeEventListener(event, refresh)
    }
  }, [onNativeSeek, onPlayback])

  return (
    <>
      <div className={`${audio ? 'flex-1' : styles.stage} relative flex min-h-48 items-center justify-center overflow-hidden bg-slate-950 text-white`}>
        {audio && !playbackError ? (
          <div className="flex w-full max-w-lg flex-col items-center gap-3 px-4 py-6 sm:px-8">
            <p className="max-w-full break-words text-center text-sm font-medium">{media.name}</p>
            <audio ref={attachMedia} src={url} aria-label={media.name} className="w-full" controls preload="metadata" onError={onError} />
          </div>
        ) : media.provider === 'youtube' ? (
          <YouTubeListeningPlayer source={media} onError={onError} onPlayback={onPlayback} />
        ) : media.provider === 'bilibili' ? (
          <BilibiliListeningPlayer source={media} onError={onError} />
        ) : media.provider === 'local' && media.kind === 'video' && !playbackError ? (
          <video
            ref={attachMedia}
            src={url}
            aria-label={media.name}
            className="absolute inset-0 size-full bg-black object-contain"
            controls
            playsInline
            preload="metadata"
            onError={onError}
          />
        ) : (
          <p className="p-4 text-center text-sm text-slate-200" role="alert">
            {t(audio ? 'languageLearning.listening.audioError' : 'languageLearning.listening.videoError')}
          </p>
        )}
        {maskToggle && <VideoSubtitleMask enabled={maskEnabled} />}
      </div>
      {!playbackError && (media.provider === 'bilibili' ? (
        <div className="flex shrink-0 justify-end border-t border-border bg-card px-4 py-1">
          {maskToggle}
        </div>
      ) : (
        <ListeningPlaybackControls
          playback={playback}
          onSeek={onSeek}
          captionNavigation={captionNavigation}
          trailingAction={(
            <>
              {maskToggle}
              <Tooltip label={skipGapsLabel} description={t('languageLearning.listening.skipCaptionGapsDescription')} className="shrink-0">
                <Button
                  variant="ghost"
                  size="sm"
                  className="w-9 px-0 aria-pressed:bg-primary/10 aria-pressed:text-primary"
                  aria-label={skipGapsLabel}
                  aria-pressed={gapSkipping.available && gapSkipping.enabled}
                  disabled={!gapSkipping.available}
                  onClick={gapSkipping.onToggle}
                >
                  <FastForward size={17} aria-hidden />
                </Button>
              </Tooltip>
            </>
          )}
        />
      ))}
    </>
  )
}
