'use client'

import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import {
  CaseSensitive,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Regex,
  Replace,
  WholeWord,
  X,
} from 'lucide-react'
import Tooltip from '@/shared/ui/Tooltip'

export interface MarkTextSearchBarProps {
  open: boolean
  showReplace: boolean
  query: string
  replacement: string
  isCaseSensitive: boolean
  isWholeWord: boolean
  isRegexp: boolean
  currentMatchIndex: number
  totalMatches: number
  regexError?: string | null
  readOnly?: boolean
  focusSignal?: number
  onQueryChange: (value: string) => void
  onReplacementChange: (value: string) => void
  onToggleReplace: () => void
  onToggleCaseSensitive: () => void
  onToggleWholeWord: () => void
  onToggleRegexp: () => void
  onFindNext: () => void
  onFindPrevious: () => void
  onReplaceOne: () => void
  onReplaceAll: () => void
  onClose: () => void
}

export function MarkTextSearchBar({
  open,
  showReplace,
  query,
  replacement,
  isCaseSensitive,
  isWholeWord,
  isRegexp,
  currentMatchIndex,
  totalMatches,
  regexError,
  readOnly = false,
  focusSignal = 0,
  onQueryChange,
  onReplacementChange,
  onToggleReplace,
  onToggleCaseSensitive,
  onToggleWholeWord,
  onToggleRegexp,
  onFindNext,
  onFindPrevious,
  onReplaceOne,
  onReplaceAll,
  onClose,
}: MarkTextSearchBarProps) {
  const { t } = useTranslation()
  const searchInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    requestAnimationFrame(() => {
      searchInputRef.current?.focus()
      searchInputRef.current?.select()
    })
  }, [open, focusSignal])

  if (!open) return null

  const matchDisplay =
    totalMatches > 0 && currentMatchIndex >= 0
      ? `${currentMatchIndex + 1} / ${totalMatches}`
      : query
        ? t('No matches')
        : '0 / 0'

  return (
    <div
      className="dt-marktext-searchbar"
      role="search"
      aria-label={t('Search')}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          onClose()
        }
      }}
    >
      <div className="dt-marktext-searchbar-row">
        {!readOnly && (
          <Tooltip label={t('Toggle replace')}>
            <button
              type="button"
              className="dt-marktext-searchbar-toggle-replace"
              aria-label={t('Toggle replace')}
              aria-expanded={showReplace}
              onClick={onToggleReplace}
            >
              {showReplace ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
          </Tooltip>
        )}

        <div className="dt-marktext-searchbar-input-wrap">
          <input
            ref={searchInputRef}
            type="text"
            className="dt-marktext-searchbar-input"
            value={query}
            placeholder={t('Find')}
            aria-label={t('Find')}
            aria-invalid={Boolean(regexError) || undefined}
            onChange={event => onQueryChange(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter') {
                event.preventDefault()
                if (event.shiftKey) {
                  onFindPrevious()
                } else {
                  onFindNext()
                }
              }
            }}
          />

          <div className="dt-marktext-searchbar-options">
            <Tooltip label={t('Match case')}>
              <button
                type="button"
                className="dt-marktext-searchbar-opt"
                aria-label={t('Match case')}
                aria-pressed={isCaseSensitive}
                onClick={onToggleCaseSensitive}
              >
                <CaseSensitive size={14} />
              </button>
            </Tooltip>
            <Tooltip label={t('Whole word')}>
              <button
                type="button"
                className="dt-marktext-searchbar-opt"
                aria-label={t('Whole word')}
                aria-pressed={isWholeWord}
                onClick={onToggleWholeWord}
              >
                <WholeWord size={14} />
              </button>
            </Tooltip>
            <Tooltip label={t('Regular expression')}>
              <button
                type="button"
                className="dt-marktext-searchbar-opt"
                aria-label={t('Regular expression')}
                aria-pressed={isRegexp}
                onClick={onToggleRegexp}
              >
                <Regex size={14} />
              </button>
            </Tooltip>
          </div>
        </div>

        <span className="dt-marktext-searchbar-count" aria-live="polite">
          {matchDisplay}
        </span>

        <div className="dt-marktext-searchbar-nav">
          <Tooltip label={t('Previous')}>
            <button
              type="button"
              className="dt-marktext-searchbar-icon-btn"
              aria-label={t('Previous')}
              disabled={totalMatches === 0}
              onClick={onFindPrevious}
            >
              <ChevronUp size={15} />
            </button>
          </Tooltip>
          <Tooltip label={t('Next')}>
            <button
              type="button"
              className="dt-marktext-searchbar-icon-btn"
              aria-label={t('Next')}
              disabled={totalMatches === 0}
              onClick={onFindNext}
            >
              <ChevronDown size={15} />
            </button>
          </Tooltip>
          <Tooltip label={t('Close')}>
            <button
              type="button"
              className="dt-marktext-searchbar-icon-btn"
              aria-label={t('Close')}
              onClick={onClose}
            >
              <X size={15} />
            </button>
          </Tooltip>
        </div>
      </div>

      {regexError && (
        <div className="dt-marktext-searchbar-error" role="alert">
          {regexError}
        </div>
      )}

      {showReplace && !readOnly && (
        <div className="dt-marktext-searchbar-row dt-marktext-searchbar-replace-row">
          <span className="dt-marktext-searchbar-replace-spacer" aria-hidden>
            <Replace size={13} />
          </span>
          <input
            type="text"
            className="dt-marktext-searchbar-input"
            value={replacement}
            placeholder={t('Replace')}
            aria-label={t('Replace')}
            onChange={event => onReplacementChange(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter') {
                event.preventDefault()
                if (event.ctrlKey || event.metaKey || event.altKey) {
                  onReplaceAll()
                } else {
                  onReplaceOne()
                }
              }
            }}
          />
          <div className="dt-marktext-searchbar-replace-actions">
            <button
              type="button"
              className="dt-marktext-searchbar-text-btn"
              disabled={totalMatches === 0}
              onClick={onReplaceOne}
            >
              {t('Replace')}
            </button>
            <button
              type="button"
              className="dt-marktext-searchbar-text-btn"
              disabled={totalMatches === 0}
              onClick={onReplaceAll}
            >
              {t('Replace all')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
