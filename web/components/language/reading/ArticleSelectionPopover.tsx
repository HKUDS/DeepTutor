'use client'

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Loader2, MessageSquareQuote } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { readingApi, type ReadingTranslation } from '@/lib/language-reading-api'
import type { Sentence } from './readingText'
import styles from './reading.module.css'

interface PassageSelection {
  start: number
  end: number
  text: string
  sentence: string
  rect: DOMRect
}

// Each paragraph carries its offset in the stored article. Range.toString() on
// the whole selection can lose paragraph separators and cross a highlighted mark.
function sourceOffset(root: HTMLElement, node: Node, offset: number, end = false): number | null {
  if (node === root) {
    const p = root.children[end ? offset - 1 : offset]
    if (!(p instanceof HTMLElement) || p.dataset.start === undefined) return null
    return Number(p.dataset.start) + (end ? (p.textContent ?? '').length : 0)
  }
  const element = node instanceof Element ? node : node.parentElement
  const paragraph = element?.closest<HTMLElement>('[data-start]')
  if (!paragraph || !root.contains(paragraph)) return null
  const prefix = document.createRange()
  prefix.selectNodeContents(paragraph)
  prefix.setEnd(node, offset)
  return Number(paragraph.dataset.start) + prefix.toString().length
}

function readSelection(
  root: HTMLElement,
  content: string,
  sentences: Sentence[]
): PassageSelection | null {
  const selection = window.getSelection()
  if (!selection?.rangeCount || selection.isCollapsed) return null
  const range = selection.getRangeAt(0)
  if (!root.contains(range.commonAncestorContainer)) return null
  const start = sourceOffset(root, range.startContainer, range.startOffset)
  const end = sourceOffset(root, range.endContainer, range.endOffset, true)
  if (start === null || end === null || end <= start) return null
  const text = content.slice(start, end).trim()
  if (!text) return null
  // Use the same verbatim boundaries as close reading, including abbreviations
  // such as “Dr.” and ranges spanning more than one sentence.
  const first = sentences.find(s => s.start + s.text.length > start)
  const last = sentences.findLast(s => s.start < end)
  const sentenceStart = first?.start ?? start
  const sentenceEnd = last ? last.start + last.text.length : end
  // On a phone a selection can span the entire viewport. Anchor to the visible
  // line nearest the moving selection handle, including for backward selections.
  const lines = Array.from(range.getClientRects?.() ?? []).filter(
    rect => rect.bottom >= 0 && rect.top <= window.innerHeight
  )
  const backwards =
    selection.focusNode === range.startContainer && selection.focusOffset === range.startOffset
  return {
    start,
    end,
    text,
    sentence: content.slice(sentenceStart, sentenceEnd).trim(),
    rect: (backwards ? lines[0] : lines.at(-1)) ?? range.getBoundingClientRect(),
  }
}

function SelectionActions({
  selection,
  articleId,
  onQuote,
  cache,
}: {
  cache: Map<string, ReadingTranslation>
  selection: PassageSelection
  articleId: string
  onQuote: (quote: string) => void
}) {
  const { t } = useTranslation()
  const key = JSON.stringify([selection.text.trim().replace(/\s+/g, ' '), selection.sentence])
  const [result, setResult] = useState<ReadingTranslation | null>(() => cache.get(key) ?? null)
  const [error, setError] = useState('')
  const { rect } = selection
  const width = Math.min(292, window.innerWidth - 16)
  const left = Math.min(
    Math.max(8, rect.left + rect.width / 2 - width / 2),
    window.innerWidth - width - 8
  )
  const position =
    rect.bottom < window.innerHeight / 2
      ? { top: rect.bottom + 6 }
      : { bottom: window.innerHeight - rect.top + 6 }

  const { text, sentence } = selection
  useEffect(() => {
    if (cache.has(key)) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const value = await readingApi.translate(articleId, text, sentence, controller.signal)
        if (!controller.signal.aborted) {
          cache.set(key, value)
          setResult(value)
        }
      } catch (err) {
        if (!controller.signal.aborted) setError((err as Error).message)
      }
    }, 275)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [articleId, cache, key, text, sentence])

  return createPortal(
    <div
      className={styles.popover}
      style={{ width, left, ...position }}
      data-selection-popover
      onMouseDown={event => event.preventDefault()}
      role="region"
      aria-label={t('englishReading.selection')}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate px-1 font-serif text-sm" lang="en">
          {selection.text}
        </span>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => onQuote(selection.text)}
          icon={<MessageSquareQuote size={15} />}
        >
          {t('englishReading.ask')}
        </Button>
      </div>
      {!result && !error && (
        <p
          role="status"
          className="flex items-center gap-2 px-1 pt-2 text-xs text-muted-foreground"
        >
          <Loader2 size={13} className="animate-spin" aria-hidden />
          {t('englishReading.translating')}
        </p>
      )}
      {result && (
        <div className="mt-2 border-t border-border px-1 pt-2" lang="zh" aria-live="polite">
          {result.pos && <span className="mr-2 text-xs text-muted-foreground">{result.pos}</span>}
          <strong className="text-sm font-semibold">{result.translation}</strong>
          {result.note && (
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{result.note}</p>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-xs text-destructive">
          {error}
        </p>
      )}
    </div>,
    document.body
  )
}

export function ArticleSelectionPopover({
  articleId,
  content,
  sentences,
  children,
  onQuote,
  enabled = true,
}: {
  articleId: string
  content: string
  sentences: Sentence[]
  children: ReactNode
  onQuote: (quote: string) => void
  enabled?: boolean
}) {
  const root = useRef<HTMLDivElement>(null)
  // The reader is keyed by article. This fast path supplements the durable SQLite cache.
  const [cache] = useState(() => new Map<string, ReadingTranslation>())
  const [selection, setSelection] = useState<PassageSelection | null>(null)
  const capture = useCallback(() => {
    if (!enabled || !root.current || document.activeElement?.closest('[data-selection-popover]'))
      return
    const current = readSelection(root.current, content, sentences)
    setSelection(
      current && current.rect.bottom >= 0 && current.rect.top <= window.innerHeight ? current : null
    )
  }, [content, enabled, sentences])

  useEffect(() => {
    const dismissOutside = (event: PointerEvent) => {
      const target = event.target
      if (
        target instanceof Element &&
        !root.current?.contains(target) &&
        !target.closest('[data-selection-popover]')
      )
        setSelection(null)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        const native = window.getSelection()
        if (native && !native.isCollapsed && root.current?.contains(native.anchorNode)) {
          native.removeAllRanges()
          event.preventDefault()
        }
        setSelection(null)
      }
    }
    document.addEventListener('selectionchange', capture)
    document.addEventListener('pointerdown', dismissOutside)
    document.addEventListener('keydown', escape)
    window.addEventListener('resize', capture)
    document.addEventListener('scroll', capture, true)
    return () => {
      document.removeEventListener('selectionchange', capture)
      document.removeEventListener('pointerdown', dismissOutside)
      document.removeEventListener('keydown', escape)
      window.removeEventListener('resize', capture)
      document.removeEventListener('scroll', capture, true)
    }
  }, [capture])

  return (
    <>
      <div ref={root} lang="en" className={styles.prose} onPointerUp={capture} onKeyUp={capture}>
        {children}
      </div>
      {selection && (
        <SelectionActions
          key={selection.start + '-' + selection.end}
          cache={cache}
          selection={selection}
          articleId={articleId}
          onQuote={quote => {
            window.getSelection()?.removeAllRanges()
            setSelection(null)
            onQuote(quote)
          }}
        />
      )}
    </>
  )
}
