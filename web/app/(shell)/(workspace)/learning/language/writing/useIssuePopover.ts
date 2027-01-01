import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'

const gap = 8
const margin = 12

type PointerLocation = { clientX: number; clientY: number }

function anchorRect(marker: HTMLElement, pointer?: PointerLocation) {
  const parts = Array.from(marker.getClientRects()).filter(part => part.width > 0 && part.height > 0)
  const hovered = pointer && parts.find(part =>
    pointer.clientX >= part.left && pointer.clientX <= part.right &&
    pointer.clientY >= part.top && pointer.clientY <= part.bottom,
  )
  return hovered || parts[0] || marker.getBoundingClientRect()
}

export function useIssuePopover<T>(enabled: boolean) {
  const [selection, setSelection] = useState<{ value: T; marker: HTMLElement; anchor: DOMRect }>()
  const [position, setPosition] = useState<CSSProperties>()
  const ref = useRef<HTMLDivElement>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const active = enabled ? selection : undefined

  const cancelClose = useCallback(() => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }, [])

  const close = useCallback(() => {
    cancelClose()
    setSelection(undefined)
    setPosition(undefined)
  }, [cancelClose])

  function scheduleClose() {
    cancelClose()
    timer.current = setTimeout(close, 180)
  }

  function open(value: T, marker: HTMLElement, pointer?: PointerLocation) {
    if (!enabled) return
    cancelClose()
    if (!pointer && selection?.marker === marker) return
    const anchor = anchorRect(marker, pointer)
    if (selection?.marker === marker && selection.anchor.left === anchor.left &&
      selection.anchor.top === anchor.top && selection.anchor.width === anchor.width &&
      selection.anchor.height === anchor.height) return
    setPosition(undefined)
    setSelection({ value, marker, anchor })
  }

  function move(value: T, marker: HTMLElement, pointer: PointerLocation) {
    if (active?.marker === marker) open(value, marker, pointer)
  }

  useLayoutEffect(() => {
    const popover = ref.current
    if (!active || !popover) return
    const { anchor } = active
    const { width, height } = popover.getBoundingClientRect()
    const below = window.innerHeight - margin - anchor.bottom - gap
    const above = anchor.top - margin - gap
    const placeBelow = height <= below || below >= above
    const availableHeight = Math.max(0, placeBelow ? below : above)
    const visibleHeight = Math.min(height, availableHeight)
    setPosition({
      left: Math.max(margin, Math.min(anchor.left, window.innerWidth - width - margin)),
      top: placeBelow ? anchor.bottom + gap : anchor.top - visibleHeight - gap,
      maxHeight: `min(50vh, 22rem, ${availableHeight}px)`,
      visibility: 'visible',
    })
  }, [active])

  // Reset the stored anchor when switching views so it cannot reappear later.
  const [previousEnabled, setPreviousEnabled] = useState(enabled)
  if (previousEnabled !== enabled) {
    setPreviousEnabled(enabled)
    if (!enabled) {
      setSelection(undefined)
      setPosition(undefined)
    }
  }

  useEffect(() => {
    if (!active) return
    function closeOutside(event: PointerEvent) {
      if (event.target instanceof Node && !ref.current?.contains(event.target) && !active?.marker.contains(event.target)) close()
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') close()
    }
    function closeOnScroll(event: Event) {
      if (!(event.target instanceof Node) || !ref.current?.contains(event.target)) close()
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener('scroll', closeOnScroll, true)
    window.addEventListener('resize', close)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener('scroll', closeOnScroll, true)
      window.removeEventListener('resize', close)
    }
  }, [active, close])

  useEffect(() => cancelClose, [cancelClose])

  return {
    active: active?.value,
    ref,
    style: position ?? { left: 0, top: 0, visibility: 'hidden' } as CSSProperties,
    open,
    move,
    close,
    scheduleClose,
    cancelClose,
  }
}
