import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { Button } from '@/shared/ui/Button'
import { formatCueTime, PLAYBACK_RANGE_MARKERS } from './media'

export type CaptionRangeEndpoint = keyof typeof PLAYBACK_RANGE_MARKERS

export type CaptionRangeDraft = {
  cues: readonly SchemaCaptionCue[]
  firstIndex: number | null
  lastIndex: number | null
  picking: CaptionRangeEndpoint | null
}

export function CaptionRangeEditor({ id, draft, canStart, active, onChoose, onStart, onStop, onClose }: {
  id: string
  draft: CaptionRangeDraft
  canStart: boolean
  active: boolean
  onChoose: (endpoint: CaptionRangeEndpoint) => void
  onStart: () => void
  onStop: () => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const startButton = useRef<HTMLButtonElement>(null)
  const endpoints = [
    { key: 'start', index: draft.firstIndex, label: t('languageLearning.listening.rangeStart') },
    { key: 'end', index: draft.lastIndex, label: t('languageLearning.listening.rangeEnd') },
  ] as const

  useEffect(() => {
    if (!draft.picking && canStart) startButton.current?.focus()
  }, [canStart, draft.picking])

  return (
    <div
      id={id}
      role="group"
      aria-label={t('languageLearning.listening.rangeRepeat')}
      className="grid shrink-0 gap-2 border-b border-border px-4 py-2.5"
      onKeyDown={event => { if (event.key === 'Escape') onClose() }}
    >
      <div className="grid grid-cols-2 gap-2">
        {endpoints.map(({ key, index, label }) => (
          <Button
            key={key}
            variant={draft.picking === key ? 'secondary' : 'ghost'}
            size="sm"
            className="min-w-0 justify-start gap-1.5 px-2"
            aria-label={`${PLAYBACK_RANGE_MARKERS[key]} · ${label}`}
            aria-pressed={draft.picking === key}
            disabled={key === 'end' && draft.firstIndex === null}
            onClick={() => onChoose(key)}
          >
            <span className="shrink-0 text-primary">{PLAYBACK_RANGE_MARKERS[key]}</span>
            <span className="truncate tabular-nums">{index === null ? label : formatCueTime(draft.cues[index].start_seconds)}</span>
          </Button>
        ))}
      </div>
      {draft.picking && (
        <p role="status" className="text-xs text-muted-foreground">
          {t(draft.picking === 'start' ? 'languageLearning.listening.pickRangeStart' : 'languageLearning.listening.pickRangeEnd')}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        {active && <Button variant="secondary" size="sm" onClick={onStop}>{t('languageLearning.listening.stopRangeRepeat')}</Button>}
        <Button ref={startButton} size="sm" disabled={!canStart} onClick={onStart}>{t('languageLearning.listening.startRangeRepeat')}</Button>
      </div>
    </div>
  )
}
