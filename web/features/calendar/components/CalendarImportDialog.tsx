'use client'

import { useRef, useState, type CSSProperties, type ChangeEvent, type FormEvent } from 'react'
import { Check, FileUp, Link2, Upload, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import HeaderActionButton from '@/features/chat/components/HeaderActionButton'
import type { CalendarEntry } from '../transport/api'
import { CALENDAR_COLORS, calendarName, type ImportDialogMode } from './CalendarRail'

export type { ImportDialogMode }

export function CalendarImportDialog({
  initialMode = 'subscribe',
  initialCalendarId = null,
  calendars,
  usedColors,
  busy,
  error,
  onClose,
  onSubscribe,
  onImport,
}: {
  initialMode?: ImportDialogMode
  initialCalendarId?: string | null
  calendars: CalendarEntry[]
  usedColors: string[]
  busy: boolean
  error: string
  onClose: () => void
  onSubscribe: (payload: { url: string; name: string | null; color: string }) => void
  onImport: (payload: {
    content: string
    calendarId: string | null
    calendarName: string | null
    color: string
  }) => void
}) {
  const { t } = useTranslation()
  const editable = calendars.filter(c => !c.subscribed)
  const [mode, setMode] = useState<ImportDialogMode>(initialMode)
  const [url, setUrl] = useState('')
  const [name, setName] = useState('')
  const [targetId, setTargetId] = useState<string>(
    initialCalendarId && editable.some(c => c.id === initialCalendarId) ? initialCalendarId : ''
  )
  const [color, setColor] = useState<string>(
    () => CALENDAR_COLORS.find(c => !usedColors.includes(c)) ?? CALENDAR_COLORS[1]
  )
  const [fileName, setFileName] = useState('')
  const [content, setContent] = useState('')
  const [fileError, setFileError] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

  const handleFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    setFileError('')
    if (file.size > 5 * 1024 * 1024) {
      setFileError(t('iCalendar file exceeds 5 MB.'))
      setContent('')
      setFileName('')
      return
    }
    const text = await file.text()
    setFileName(file.name)
    setContent(text)
    if (!name.trim()) {
      const stem = file.name.replace(/\.ics$/i, '').trim()
      if (stem) setName(stem.slice(0, 80))
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    if (mode === 'subscribe') {
      if (!url.trim()) return
      onSubscribe({
        url: url.trim(),
        name: name.trim() || null,
        color,
      })
    } else {
      if (!content) return
      onImport({
        content,
        calendarId: targetId || null,
        calendarName: targetId ? null : name.trim() || null,
        color,
      })
    }
  }

  const canSubmit = mode === 'subscribe' ? Boolean(url.trim()) : Boolean(content)
  const activeError = fileError || error

  return (
    <form className="dt-cal-editor dt-cal-import-dialog" onSubmit={submit}>
      <div className="dt-cal-editor-head">
        <span className="dt-cal-editor-kicker">{t('Import or subscribe')}</span>
        <HeaderActionButton icon={X} label={t('Close')} onClick={onClose} />
      </div>

      <div className="dt-cal-import-tabs" role="tablist" aria-label={t('Import or subscribe')}>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'subscribe'}
          onClick={() => {
            setMode('subscribe')
            setFileError('')
          }}
        >
          <Link2 aria-hidden size={13} strokeWidth={1.8} />
          <span>{t('Subscribe via URL')}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'import'}
          onClick={() => {
            setMode('import')
            setFileError('')
          }}
        >
          <Upload aria-hidden size={13} strokeWidth={1.8} />
          <span>{t('Import .ics')}</span>
        </button>
      </div>

      <fieldset disabled={busy} className="dt-cal-import-body">
        {mode === 'subscribe' ? (
          <>
            <label className="dt-cal-import-label">
              <span>{t('iCalendar URL')}</span>
              <input
                autoFocus
                type="text"
                required
                className="dt-cal-import-input"
                aria-label={t('iCalendar URL')}
                placeholder={t('Paste .ics or webcal:// URL')}
                maxLength={2000}
                value={url}
                onChange={e => setUrl(e.target.value)}
              />
            </label>
            <p className="dt-cal-rail-hint">
              {t('Paste an iCalendar (.ics) URL from Google Calendar, Apple Calendar, or Outlook.')}
            </p>
            <label className="dt-cal-import-label">
              <span>{t('Calendar name')}</span>
              <input
                type="text"
                className="dt-cal-import-input"
                aria-label={t('Calendar name')}
                placeholder={t('Calendar name (optional)')}
                maxLength={80}
                value={name}
                onChange={e => setName(e.target.value)}
              />
            </label>
            <ColorSwatches color={color} onChange={setColor} label={t('Color')} />
          </>
        ) : (
          <>
            <div className="dt-cal-import-label">
              <span>{t('iCalendar file')}</span>
              <input
                ref={fileRef}
                type="file"
                accept=".ics,text/calendar"
                className="sr-only"
                aria-label={t('iCalendar file')}
                onChange={e => void handleFile(e)}
              />
              <button
                type="button"
                className="dt-cal-file-picker"
                onClick={() => fileRef.current?.click()}
              >
                <FileUp aria-hidden size={14} strokeWidth={1.8} />
                <span className="truncate">{fileName || t('Choose .ics file')}</span>
              </button>
            </div>

            <label className="dt-cal-import-label">
              <span>{t('Import into')}</span>
              <select
                aria-label={t('Import into')}
                className="dt-cal-import-input"
                value={targetId}
                onChange={e => setTargetId(e.target.value)}
              >
                <option value="">{t('New calendar')}</option>
                {editable.map(entry => (
                  <option key={entry.id} value={entry.id}>
                    {calendarName(entry, t)}
                  </option>
                ))}
              </select>
            </label>

            {!targetId && (
              <>
                <label className="dt-cal-import-label">
                  <span>{t('Calendar name')}</span>
                  <input
                    type="text"
                    className="dt-cal-import-input"
                    aria-label={t('Calendar name')}
                    placeholder={t('Calendar name (optional)')}
                    maxLength={80}
                    value={name}
                    onChange={e => setName(e.target.value)}
                  />
                </label>
                <ColorSwatches color={color} onChange={setColor} label={t('Color')} />
              </>
            )}
          </>
        )}
      </fieldset>

      {activeError && <p role="alert">{activeError}</p>}

      <div className="dt-cal-editor-footer">
        <button type="button" disabled={busy} onClick={onClose}>
          {t('Cancel')}
        </button>
        <button type="submit" className="dt-cal-primary" disabled={busy || !canSubmit}>
          {t(mode === 'subscribe' ? 'Subscribe' : 'Import')}
        </button>
      </div>
    </form>
  )
}

function ColorSwatches({
  color,
  onChange,
  label,
}: {
  color: string
  onChange: (next: string) => void
  label: string
}) {
  return (
    <div className="dt-cal-color-grid dt-cal-import-colors" role="radiogroup" aria-label={label}>
      {CALENDAR_COLORS.map(candidate => (
        <button
          key={candidate}
          type="button"
          role="radio"
          aria-checked={candidate === color}
          aria-label={candidate}
          className="dt-cal-color"
          style={{ '--ev': candidate } as CSSProperties}
          onClick={() => onChange(candidate)}
        >
          {candidate === color && <Check size={11} strokeWidth={3} />}
        </button>
      ))}
    </div>
  )
}
