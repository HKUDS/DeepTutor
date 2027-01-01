import { CaptionsOff, MoveDiagonal2 } from 'lucide-react'
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'
import styles from './listening.module.css'

type MaskBounds = { left: number; top: number; width: number; height: number }
type MaskAction = 'move' | 'resize'
type MaskDrag = {
  id: number
  action: MaskAction
  x: number
  y: number
  width: number
  height: number
  bounds: MaskBounds
}

const initialBounds: MaskBounds = { left: 14, top: 72, width: 72, height: 16 }
const arrowOffsets: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
}

function adjustMask(bounds: MaskBounds, action: MaskAction, dx: number, dy: number): MaskBounds {
  if (action === 'move') {
    return {
      ...bounds,
      left: Math.min(100 - bounds.width, Math.max(0, bounds.left + dx)),
      top: Math.min(100 - bounds.height, Math.max(0, bounds.top + dy)),
    }
  }
  return {
    ...bounds,
    width: Math.min(100 - bounds.left, Math.max(12, bounds.width + dx)),
    height: Math.min(100 - bounds.top, Math.max(8, bounds.height + dy)),
  }
}

export function VideoSubtitleMaskToggle({ enabled, onToggle }: { enabled: boolean; onToggle: () => void }) {
  const { t } = useTranslation()
  const label = t('languageLearning.listening.videoSubtitleMask')

  return (
    <Tooltip label={label} className="shrink-0">
      <Button
        variant="ghost"
        size="sm"
        className="w-9 px-0 aria-pressed:bg-primary/10 aria-pressed:text-primary"
        aria-label={label}
        aria-pressed={enabled}
        onClick={onToggle}
      >
        <CaptionsOff size={17} aria-hidden />
      </Button>
    </Tooltip>
  )
}

export function VideoSubtitleMask({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation()
  const [bounds, setBounds] = useState(initialBounds)
  const frameRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<MaskDrag | null>(null)

  useEffect(() => {
    if (!enabled) dragRef.current = null
  }, [enabled])

  function beginDrag(event: PointerEvent<HTMLButtonElement>, action: MaskAction) {
    if (event.button !== 0 || dragRef.current) return
    const frame = frameRef.current?.getBoundingClientRect()
    if (!frame?.width || !frame.height) return
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      id: event.pointerId, action, x: event.clientX, y: event.clientY,
      width: frame.width, height: frame.height, bounds,
    }
  }

  function updateDrag(event: PointerEvent<HTMLButtonElement>) {
    const drag = dragRef.current
    if (!drag || drag.id !== event.pointerId) return
    const dx = (event.clientX - drag.x) / drag.width * 100
    const dy = (event.clientY - drag.y) / drag.height * 100
    setBounds(adjustMask(drag.bounds, drag.action, dx, dy))
  }

  function endDrag(event: PointerEvent<HTMLButtonElement>) {
    if (dragRef.current?.id === event.pointerId) dragRef.current = null
  }

  function dragControls(action: MaskAction) {
    return {
      'aria-keyshortcuts': 'ArrowUp ArrowDown ArrowLeft ArrowRight',
      onPointerDown: (event: PointerEvent<HTMLButtonElement>) => beginDrag(event, action),
      onPointerMove: updateDrag,
      onPointerUp: endDrag,
      onPointerCancel: endDrag,
      onLostPointerCapture: endDrag,
      onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
        const offset = arrowOffsets[event.key]
        if (!offset) return
        event.preventDefault()
        const step = event.shiftKey ? 5 : 1
        setBounds(current => adjustMask(current, action, offset[0] * step, offset[1] * step))
      },
    }
  }

  if (!enabled) return null

  return (
    <div ref={frameRef} className="pointer-events-none absolute inset-0 z-10">
      <div
        className={styles.videoSubtitleMask}
        style={{ left: `${bounds.left}%`, top: `${bounds.top}%`, width: `${bounds.width}%`, height: `${bounds.height}%` }}
      >
        <button
          type="button"
          aria-label={t('languageLearning.listening.moveSubtitleMask')}
          className="absolute inset-0 touch-none cursor-move rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-white"
          {...dragControls('move')}
        />
        <button
          type="button"
          aria-label={t('languageLearning.listening.resizeSubtitleMask')}
          className="absolute bottom-0 right-0 grid size-6 touch-none cursor-nwse-resize place-items-center rounded-br-md rounded-tl-md bg-black/55 text-white/90 hover:bg-black/75 focus-visible:outline focus-visible:outline-2 focus-visible:outline-white"
          {...dragControls('resize')}
        >
          <MoveDiagonal2 size={13} aria-hidden />
        </button>
      </div>
    </div>
  )
}
