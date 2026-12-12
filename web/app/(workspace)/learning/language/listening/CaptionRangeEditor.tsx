import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaCaptionCue } from '@/contracts/generated/api'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import { captionEndTime, captionRangeTimes } from './caption-timing'
import { formatCueTime, PLAYBACK_RANGE_MARKERS } from './media'

export type CaptionRangeEndpoint = keyof typeof PLAYBACK_RANGE_MARKERS

export type CaptionRangeDraft = {
  cues: readonly SchemaCaptionCue[]
  firstIndex: number | null
  lastIndex: number | null
  picking: CaptionRangeEndpoint
  singleEndpoint?: boolean
}

function formatRangeDuration(seconds: number) {
  const rounded = Math.max(1, Math.round(seconds))
  return rounded < 60 ? `${rounded}s` : formatCueTime(rounded)
}

export function CaptionRangeEditor({
  id, cues, duration, firstIndex, lastIndex, picking, active, onChoose, onStop, onCancelPicking,
}: {
  id: string
  cues: readonly SchemaCaptionCue[]
  duration: number
  firstIndex: number | null
  lastIndex: number | null
  picking: CaptionRangeEndpoint | null
  active: boolean
  onChoose: (endpoint: CaptionRangeEndpoint) => void
  onStop: () => void
  onCancelPicking: () => void
}) {
  const { t } = useTranslation()
  const limit = duration || Infinity
  const startCue = firstIndex !== null ? cues[firstIndex] : undefined
  const endCue = lastIndex !== null ? cues[lastIndex] : undefined
  const rawEndTime = lastIndex !== null && endCue ? Math.min(captionEndTime(cues, lastIndex) ?? limit, limit) : undefined
  const endDisplayTime = rawEndTime !== undefined && Number.isFinite(rawEndTime) ? rawEndTime : endCue?.start_seconds
  const rangeTimes = firstIndex !== null && lastIndex !== null
    ? captionRangeTimes(cues, { firstIndex, lastIndex }, duration)
    : null
  const cueCount = rangeTimes && firstIndex !== null && lastIndex !== null ? lastIndex - firstIndex + 1 : 0
  const stopLabel = t('languageLearning.listening.stopRangeRepeat')

  const endpoints = [
    {
      key: 'start',
      time: startCue?.start_seconds,
      label: t('languageLearning.listening.rangeStart'),
      disabled: false,
    },
    {
      key: 'end',
      time: endDisplayTime,
      label: t('languageLearning.listening.rangeEnd'),
      disabled: firstIndex === null && lastIndex === null,
    },
  ] as const

  return (
    <div
      id={id}
      role="group"
      aria-label={t('languageLearning.listening.rangeRepeat')}
      data-picking={picking ?? undefined}
      className={`grid shrink-0 gap-1.5 border-b border-border px-4 py-2 ${active && !picking ? 'bg-primary/5' : 'bg-muted/30'}`}
      onKeyDown={event => {
        if (event.key === 'Escape' && picking) onCancelPicking()
      }}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <div className="flex min-w-0 items-center gap-1">
          {endpoints.map(({ key, time, label, disabled }, idx) => (
            <div key={key} className="flex min-w-0 items-center gap-1">
              {idx === 1 && <span aria-hidden className="text-xs text-muted-foreground">–</span>}
              <Button
                variant={picking === key ? 'secondary' : 'ghost'}
                size="sm"
                className={`h-7 min-w-0 gap-1 px-2 text-xs ${picking === key ? 'ring-1 ring-primary/40' : ''}`}
                aria-label={`${PLAYBACK_RANGE_MARKERS[key]} · ${label}`}
                aria-pressed={picking === key}
                disabled={disabled}
                onClick={() => onChoose(key)}
              >
                <span className="shrink-0 font-semibold text-primary">{PLAYBACK_RANGE_MARKERS[key]}</span>
                <span className="truncate tabular-nums">
                  {time === undefined ? label : formatCueTime(time)}
                </span>
              </Button>
            </div>
          ))}
        </div>

        {rangeTimes && !picking && (
          <span className="text-xs tabular-nums text-muted-foreground">
            {t('languageLearning.listening.rangeSummary', {
              count: cueCount,
              duration: formatRangeDuration(rangeTimes.end - rangeTimes.start),
            })}
          </span>
        )}

        <div className="ml-auto flex items-center gap-1">
          {picking ? (
            <Button variant="ghost" size="sm" className="h-7 px-2 text-xs text-muted-foreground" onClick={onCancelPicking}>
              {t('Cancel')}
            </Button>
          ) : active ? (
            <Tooltip label={stopLabel}>
              <Button
                variant="ghost"
                size="sm"
                className="size-7 px-0 text-muted-foreground hover:text-foreground"
                aria-label={stopLabel}
                onClick={onStop}
              >
                <X size={15} aria-hidden />
              </Button>
            </Tooltip>
          ) : null}
        </div>
      </div>

      {picking && (
        <p role="status" className="text-xs text-muted-foreground">
          {t(picking === 'start' ? 'languageLearning.listening.pickRangeStart' : 'languageLearning.listening.pickRangeEnd')}
        </p>
      )}
    </div>
  )
}
