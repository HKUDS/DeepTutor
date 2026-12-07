import { useTranslation } from 'react-i18next'
import type { ListeningSource } from './media'

export function BilibiliListeningPlayer({
  source,
  onError,
}: {
  source: ListeningSource
  onError: () => void
}) {
  const { t } = useTranslation()
  const params = new URLSearchParams({
    bvid: source.video_id,
    p: String(source.page),
    t: String(source.start_seconds),
    autoplay: '0',
    danmaku: '0',
  })

  return (
    <iframe
      className="absolute inset-0 size-full border-0"
      src={`https://player.bilibili.com/player.html?${params}`}
      title={t('languageLearning.listening.bilibiliPlayer')}
      referrerPolicy="strict-origin-when-cross-origin"
      allow="fullscreen; picture-in-picture"
      allowFullScreen
      onError={onError}
    />
  )
}
