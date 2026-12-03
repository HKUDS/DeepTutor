'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Code2, Eye } from 'lucide-react'
import Tooltip from '@/shared/ui/Tooltip'

export interface MarkTextSourceViewProps {
  value: string
  readOnly?: boolean
  autoFocus?: boolean
  placeholder?: string
  testId?: string
  ariaLabel?: string
  className?: string
  onChange: (nextMarkdown: string) => void
  onExitSourceMode?: () => void
  onShortcutKeyDown?: (event: React.KeyboardEvent<HTMLTextAreaElement>) => boolean
}

export function MarkTextSourceView({
  value,
  readOnly = false,
  autoFocus = true,
  placeholder,
  testId,
  ariaLabel,
  className = '',
  onChange,
  onExitSourceMode,
  onShortcutKeyDown,
}: MarkTextSourceViewProps) {
  const { t } = useTranslation()
  const [compositionDraft, setCompositionDraft] = useState<string | null>(null)
  const isComposingRef = useRef(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const gutterRef = useRef<HTMLDivElement>(null)

  const displayValue = compositionDraft ?? value

  useEffect(() => {
    if (!autoFocus) return
    requestAnimationFrame(() => {
      textareaRef.current?.focus()
    })
  }, [autoFocus])

  const lines = useMemo(() => {
    const count = Math.max(1, displayValue.split('\n').length)
    return Array.from({ length: count }, (_, idx) => idx + 1)
  }, [displayValue])

  const syncScroll = () => {
    if (gutterRef.current && textareaRef.current) {
      gutterRef.current.scrollTop = textareaRef.current.scrollTop
    }
  }

  const handleTabIndent = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (readOnly) return
    const el = event.currentTarget
    const start = el.selectionStart
    const end = el.selectionEnd
    event.preventDefault()

    if (event.shiftKey) {
      const lineStart = displayValue.lastIndexOf('\n', Math.max(0, start - 1)) + 1
      const lineSlice = displayValue.slice(lineStart, end)
      const unindented = lineSlice.replace(/^ {1,2}/gm, '')
      const removed = lineSlice.length - unindented.length
      if (removed === 0) return
      const next = `${displayValue.slice(0, lineStart)}${unindented}${displayValue.slice(end)}`
      onChange(next)
      requestAnimationFrame(() => {
        el.selectionStart = Math.max(lineStart, start - Math.min(2, removed))
        el.selectionEnd = Math.max(lineStart, end - removed)
      })
      return
    }

    const next = `${displayValue.slice(0, start)}  ${displayValue.slice(end)}`
    onChange(next)
    requestAnimationFrame(() => {
      el.selectionStart = start + 2
      el.selectionEnd = start + 2
    })
  }

  return (
    <div
      className={`dt-marktext-source-view ${className}`.trim()}
      data-read-only={readOnly || undefined}
    >
      <div className="dt-marktext-source-header">
        <span className="dt-marktext-source-badge">
          <Code2 size={13} />
          {t('Source code mode')}
        </span>
        <span className="dt-marktext-source-meta">
          {lines.length} · {displayValue.length}
        </span>
        {onExitSourceMode && (
          <Tooltip label={t('Exit source code mode')}>
            <button
              type="button"
              className="dt-marktext-source-exit"
              onClick={onExitSourceMode}
              aria-label={t('Exit source code mode')}
            >
              <Eye size={13} />
              <span>{t('Exit source code mode')}</span>
            </button>
          </Tooltip>
        )}
      </div>

      <div className="dt-marktext-source-body">
        <div ref={gutterRef} className="dt-marktext-source-gutter" aria-hidden>
          {lines.map(num => (
            <div key={num} className="dt-marktext-source-lineno">
              {num}
            </div>
          ))}
        </div>

        <textarea
          ref={textareaRef}
          className="dt-marktext-source-textarea"
          data-testid={testId}
          value={displayValue}
          readOnly={readOnly}
          placeholder={placeholder}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          aria-label={ariaLabel || t('Source code mode')}
          onScroll={syncScroll}
          onCompositionStart={event => {
            isComposingRef.current = true
            setCompositionDraft(event.currentTarget.value)
          }}
          onCompositionEnd={event => {
            isComposingRef.current = false
            const next = event.currentTarget.value
            setCompositionDraft(null)
            onChange(next)
          }}
          onChange={event => {
            const next = event.target.value
            if (isComposingRef.current) {
              setCompositionDraft(next)
            } else {
              onChange(next)
            }
          }}
          onKeyDown={event => {
            if (onShortcutKeyDown?.(event)) {
              return
            }
            if ((event.ctrlKey || event.metaKey) && event.key === '/') {
              event.preventDefault()
              onExitSourceMode?.()
              return
            }
            if (event.key === 'Tab' && !isComposingRef.current) {
              handleTabIndent(event)
            }
          }}
        />
      </div>
    </div>
  )
}
