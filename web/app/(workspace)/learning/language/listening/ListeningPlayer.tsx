import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { html5PlayerController, WATCHING_PLAYBACK_RATES } from '@/lib/video-player-controller'
import { BilibiliListeningPlayer } from './BilibiliListeningPlayer'
import { ListeningPlaybackControls, type ListeningPlayback, type ReportListeningPlayback } from './ListeningPlaybackControls'
import { YouTubeListeningPlayer } from './YouTubeListeningPlayer'
import type { ListeningMedia } from './media'
import styles from './listening.module.css'

const HTML_PLAYBACK_RATES = [0.5, ...WATCHING_PLAYBACK_RATES]
const MEDIA_EVENTS = ['loadedmetadata', 'durationchange', 'timeupdate', 'play', 'pause', 'ended', 'ratechange', 'seeked'] as const

export function ListeningPlayer({ media, url, playbackError, onError }: {
  media: ListeningMedia
  url?: string
  playbackError: boolean
  onError: () => void
}) {
  const { t } = useTranslation()
  const [playback, setPlayback] = useState<ListeningPlayback | null>(null)
  const audio = media.provider === 'audio-link' || (media.provider === 'local' && media.kind === 'audio')

  const reportPlayback = useCallback<ReportListeningPlayback>((controller, playing, rates) => {
    const length = controller.duration()
    const duration = Number.isFinite(length) && length > 0 ? length : 0
    const time = Math.max(0, Math.min(controller.currentTime(), duration || Infinity))
    const rate = controller.playbackRate()
    setPlayback(previous => {
      if (previous?.controller === controller && previous.time === time && previous.duration === duration &&
          previous.playing === playing && previous.rate === rate && previous.rates === rates) return previous
      return { controller, time, duration, playing, rate, rates }
    })
  }, [])

  const attachMedia = useCallback((element: HTMLMediaElement | null) => {
    if (!element) return
    const controller = {
      ...html5PlayerController(element),
      play: () => { void element.play().catch(() => {}) },
    }
    const refresh = () => reportPlayback(controller, !element.paused && !element.ended, HTML_PLAYBACK_RATES)
    for (const event of MEDIA_EVENTS) element.addEventListener(event, refresh)
    refresh()
    return () => {
      for (const event of MEDIA_EVENTS) element.removeEventListener(event, refresh)
    }
  }, [reportPlayback])

  return (
    <>
      <div className={`${audio ? 'flex-1' : styles.stage} relative flex min-h-48 items-center justify-center overflow-hidden bg-slate-950 text-white`}>
        {audio && !playbackError ? (
          <div className="flex w-full max-w-lg flex-col items-center gap-3 px-4 py-6 sm:px-8">
            <p className="max-w-full break-words text-center text-sm font-medium">{media.name}</p>
            <audio ref={attachMedia} src={url} aria-label={media.name} className="w-full" controls preload="metadata" onError={onError} />
          </div>
        ) : media.provider === 'youtube' ? (
          <YouTubeListeningPlayer source={media} onError={onError} onPlayback={reportPlayback} />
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
      </div>
      {media.provider !== 'bilibili' && !playbackError && <ListeningPlaybackControls playback={playback} />}
    </>
  )
}
