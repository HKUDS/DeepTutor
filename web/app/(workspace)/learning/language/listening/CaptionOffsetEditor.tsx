import { Minus, Plus, RotateCcw } from 'lucide-react'
import { useEffect, useRef, type CSSProperties, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import {
  CAPTION_OFFSET_STEP_SECONDS,
  formatCaptionOffset,
  MAX_CAPTION_OFFSET_SECONDS,
  normalizeCaptionOffset,
} from './caption-timing'
import styles from './listening.module.css'

const DEFAULT_SLIDER_LIMIT_SECONDS = 15

export function CaptionOffsetEditor({ id, offsetSeconds, triggerRef, onChange, onClose }: {
  id: string
  offsetSeconds: number
  triggerRef: RefObject<HTMLButtonElement | null>
  onChange: (nextOffset: number) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const popoverRef = useRef<HTMLDivElement>(null)
  const offset = normalizeCaptionOffset(offsetSeconds)
  const sliderLimit = Math.min(
    MAX_CAPTION_OFFSET_SECONDS,
    Math.max(DEFAULT_SLIDER_LIMIT_SECONDS, Math.ceil(Math.abs(offset) / 5) * 5),
  )
  const percent = ((offset + sliderLimit) / (sliderLimit * 2)) * 100
  const fillStart = `${Math.min(50, percent)}%`
  const fillEnd = `${Math.max(50, percent)}%`
  const formatted = formatCaptionOffset(offset)
  const earlierLabel = t('languageLearning.listening.shiftCaptionsEarlier')
  const laterLabel = t('languageLearning.listening.shiftCaptionsLater')
  const resetLabel = t('languageLearning.listening.resetCaptionOffset')

  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null
      if (!target) return
      if (popoverRef.current?.contains(target) || triggerRef.current?.contains(target)) return
      onClose()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      onClose()
      triggerRef.current?.focus()
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [onClose, triggerRef])

  function applyStep(delta: number) {
    onChange(normalizeCaptionOffset(offset + delta))
  }

  return (
    <div
      ref={popoverRef}
      id={id}
      role="dialog"
      aria-label={t('languageLearning.listening.captionOffset')}
      className={`dt-popover ${styles.captionOffsetPopover}`}
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <output
          aria-live="polite"
          className="font-mono text-sm font-semibold tabular-nums text-foreground"
        >
          {formatted}
        </output>
        <Tooltip label={resetLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 px-0"
            aria-label={resetLabel}
            disabled={offset === 0}
            onClick={() => onChange(0)}
          >
            <RotateCcw size={14} aria-hidden />
          </Button>
        </Tooltip>
      </div>

      <div className="flex items-center gap-1.5">
        <Tooltip label={earlierLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 shrink-0 px-0"
            aria-label={earlierLabel}
            disabled={offset <= -MAX_CAPTION_OFFSET_SECONDS}
            onClick={() => applyStep(-CAPTION_OFFSET_STEP_SECONDS)}
          >
            <Minus size={14} aria-hidden />
          </Button>
        </Tooltip>

        <div className="relative flex min-w-0 flex-1 items-center">
          <span
            aria-hidden
            className="pointer-events-none absolute left-1/2 top-1/2 h-2.5 w-px -translate-x-1/2 -translate-y-1/2 bg-border"
          />
          <input
            type="range"
            aria-label={t('languageLearning.listening.captionOffset')}
            aria-valuetext={formatted}
            min={-sliderLimit}
            max={sliderLimit}
            step={CAPTION_OFFSET_STEP_SECONDS}
            value={offset}
            onChange={event => onChange(normalizeCaptionOffset(event.currentTarget.valueAsNumber))}
            style={{ '--offset-fill-start': fillStart, '--offset-fill-end': fillEnd } as CSSProperties}
            className={`${styles.captionOffsetSlider} relative z-10 block h-6 w-full cursor-pointer appearance-none rounded-md bg-transparent focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring`}
          />
        </div>

        <Tooltip label={laterLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 shrink-0 px-0"
            aria-label={laterLabel}
            disabled={offset >= MAX_CAPTION_OFFSET_SECONDS}
            onClick={() => applyStep(CAPTION_OFFSET_STEP_SECONDS)}
          >
            <Plus size={14} aria-hidden />
          </Button>
        </Tooltip>
      </div>

      <div aria-hidden className="mt-0.5 flex items-center justify-between px-8 font-mono text-[10px] tabular-nums text-muted-foreground">
        <span>{`-${sliderLimit}s`}</span>
        <span>0</span>
        <span>{`+${sliderLimit}s`}</span>
      </div>
    </div>
  )
}
