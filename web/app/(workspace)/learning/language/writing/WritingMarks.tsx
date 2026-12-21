import { Locate, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { IconButton } from '@/shared/ui/IconButton'
import type { WritingMarkUpdate } from './api'
import { markColor, markColors, type LocatedWritingMark } from './writing-marks'
import type { WritingRange } from './writing-ranges'

export function WritingMarks({ marks, pending, onLocate, onUpdate, onRemove }: {
  marks: LocatedWritingMark[]
  pending: boolean
  onLocate: (range: WritingRange) => void
  onUpdate: (id: string, update: WritingMarkUpdate) => void
  onRemove: (id: string) => void
}) {
  const { t } = useTranslation()
  if (!marks.length) return <p className="text-sm text-muted-foreground">{t('languageWriting.marksEmpty')}</p>
  return (
    <ul className="divide-y divide-border">
      {marks.map(mark => (
        <li key={mark.id} className="grid gap-1.5 py-2 first:pt-0">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span className={`size-2 rounded-full ${markColor(mark.color).dot}`} aria-hidden />
              {t(markColor(mark.color).label)}
            </span>
            <IconButton size="sm" label={t('languageWriting.removeMark')} icon={<Trash2 size={14} aria-hidden />}
              disabled={pending} onClick={() => onRemove(mark.id)} />
          </div>
          <blockquote className="line-clamp-3 whitespace-pre-wrap break-words ps-2 text-sm"
            dir="auto">{mark.quote}</blockquote>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {mark.range ? (
              <Button size="sm" variant="ghost" icon={<Locate size={14} aria-hidden />}
                onClick={() => { if (mark.range) onLocate(mark.range) }}>{t('languageCoach.locatePassage')}</Button>
            ) : <span className="text-xs text-muted-foreground">{t('languageWriting.markUnlocatable')}</span>}
            <label className="flex items-center gap-1 text-xs text-muted-foreground">
              <input type="checkbox" className="accent-primary" checked={mark.addressed} disabled={pending}
                onChange={event => onUpdate(mark.id, { addressed: event.target.checked })} />
              {t('languageWriting.suggestionAddressed')}
            </label>
          </div>
          <div role="group" aria-label={t('languageWriting.changeMarkColor')} className="flex items-center gap-1">
            {markColors.map(({ color, label, dot }) => (
              <button key={color} type="button" aria-label={t(label)} title={t(label)} aria-pressed={mark.color === color}
                className="grid size-6 place-items-center rounded-full hover:bg-muted focus-visible:outline focus-visible:outline-ring aria-pressed:ring-1 aria-pressed:ring-border"
                disabled={pending} onClick={() => { if (mark.color !== color) onUpdate(mark.id, { color }) }}>
                <span className={`size-3 rounded-full ${dot}`} aria-hidden />
              </button>
            ))}
          </div>
        </li>
      ))}
    </ul>
  )
}
