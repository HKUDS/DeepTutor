'use client'

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FileArchive, FolderOpen, Upload } from 'lucide-react'
import {
  MAX_IMPORT_BYTES,
  confirmImport,
  uploadImportPreview,
  type ImportPreview,
  type ImportResult,
} from '@/features/settings/api/data-import'
import { notifySessionsChanged } from '@/lib/session-events'
import { selectWorkspace } from '@/lib/workspace-scope'

export default function DataImportPanel({
  label,
  onImported,
}: {
  label: (store: string) => string
  onImported: () => void
}) {
  const { t } = useTranslation()
  const [progress, setProgress] = useState<number | null>(null)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [name, setName] = useState('')
  const [importing, setImporting] = useState(false)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [error, setError] = useState('')
  const busy = progress !== null || importing

  async function validate(file: File) {
    setPreview(null)
    setResult(null)
    setError('')
    if (file.size > MAX_IMPORT_BYTES) {
      setError(t('The ZIP is larger than 1 GiB.'))
      return
    }
    setName(
      file.name
        .replace(/\.zip$/i, '')
        .trim()
        .slice(0, 100)
    )
    setProgress(0)
    try {
      setPreview(await uploadImportPreview(file, setProgress))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setProgress(null)
    }
  }

  async function submit() {
    if (!preview) return
    setImporting(true)
    setError('')
    try {
      setResult(await confirmImport(preview.preview_id, name.trim()))
      setPreview(null)
      notifySessionsChanged()
      onImported()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      onImported()
    } finally {
      setImporting(false)
    }
  }

  // Known blockers are shown in the user's language; others keep the server text.
  const blockerText: Record<string, string> = {
    pocketbase_bundle: t(
      'This ZIP was exported from a PocketBase conversation store. Importing PocketBase data is not supported yet.'
    ),
    pocketbase_destination: t(
      'This server stores conversations in PocketBase. Importing into PocketBase is not supported yet.'
    ),
    knowledge_base: t(
      'These conversations use a knowledge base. Importing knowledge bases is not supported yet.'
    ),
    active_turn: t('These conversations have an answer that never finished.'),
    missing_attachment: t('Attachments of these conversations are missing from the ZIP.'),
    empty: t('This ZIP contains nothing that can be imported yet.'),
    newer_app: t(
      'This ZIP was made by a newer version of DeepTutor. Update DeepTutor before importing it.'
    ),
    newer_schema: t('This ZIP uses a newer data format. Update DeepTutor before importing it.'),
  }
  const warningText: Record<string, string> = {
    unknown_version: t(
      'This ZIP comes from an older DeepTutor that did not record its version; its contents were checked directly.'
    ),
    unknown_presentation: t('Some presented files use an unknown layout and were skipped.'),
  }
  const storeLabel = (store: string) =>
    label(store.startsWith('historical-') ? 'historical_archive' : store)
  const blocked = !!preview?.blockers.length

  return (
    <div className="space-y-3 rounded-xl border border-[var(--border)] p-4">
      <h3 className="flex items-center gap-2 text-sm font-medium">
        <FileArchive size={14} />
        {t('Import from ZIP')}
      </h3>
      <p className="text-sm text-[var(--muted-foreground)]">
        {t(
          'Create a new workspace from a data export made on another computer. Conversations with their attachments and generated files are imported; existing workspaces are not changed.'
        )}
      </p>
      <label
        className={`relative inline-flex items-center gap-2 rounded-lg border border-[var(--border)] px-3 py-2 text-sm ${busy ? 'opacity-40' : 'cursor-pointer'}`}
      >
        <Upload size={14} />
        {t('Choose ZIP file')}
        <input
          type="file"
          accept=".zip,application/zip"
          className="sr-only"
          disabled={busy}
          aria-label={t('Choose ZIP file')}
          onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void validate(file)
          }}
        />
      </label>
      {progress !== null ? (
        <div role="status" className="space-y-1 text-sm">
          <p>
            {progress < 1
              ? t('Uploading… {{percent}}%', { percent: Math.round(progress * 100) })
              : t('Checking the ZIP…')}
          </p>
          <progress className="w-full" max={1} value={progress} />
        </div>
      ) : null}
      {preview ? (
        <div className="space-y-3">
          <p className="text-sm">
            {t('{{count}} conversations', { count: preview.conversation_count })} ·{' '}
            {t('{{count}} messages', { count: preview.message_count })} ·{' '}
            {t('{{count}} attachments', { count: preview.attachment_count })} ·{' '}
            {t('{{count}} files', { count: preview.file_count })}
          </p>
          {preview.not_imported.length ? (
            <p className="text-xs text-[var(--muted-foreground)]">
              {t('Not imported in this version')}: {preview.not_imported.map(storeLabel).join(', ')}
            </p>
          ) : null}
          {preview.warnings.map((warning, index) => (
            <p key={`${warning.code}-${index}`} className="text-xs text-[var(--muted-foreground)]">
              {warningText[warning.code] ?? warning.message}
            </p>
          ))}
          {blocked ? (
            <div role="alert" className="space-y-2 text-sm text-[var(--destructive)]">
              <p className="font-medium">{t('This ZIP cannot be imported.')}</p>
              {preview.blockers.map((row, index) => (
                <div key={`${row.code}-${index}`}>
                  <p>
                    {blockerText[row.code] ?? row.message}
                    {row.store ? ` (${storeLabel(row.store)})` : null}
                  </p>
                  {row.conversations.length ? (
                    <ul className="ml-5 list-disc text-xs">
                      {row.conversations.map(title => (
                        <li key={title}>{title}</li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              ))}
            </div>
          ) : (
            <div className="flex flex-wrap items-end gap-2">
              <label className="min-w-0 flex-1 space-y-1 text-sm">
                <span>{t('New workspace name')}</span>
                <input
                  value={name}
                  maxLength={100}
                  disabled={importing}
                  onChange={event => setName(event.target.value)}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] p-2"
                />
              </label>
              <button
                disabled={importing || !name.trim()}
                onClick={() => void submit()}
                className="inline-flex items-center gap-2 rounded-lg bg-[var(--primary)] px-3 py-2 text-sm text-[var(--primary-foreground)] disabled:opacity-40"
              >
                <FileArchive size={14} />
                {importing ? t('Importing…') : t('Import')}
              </button>
            </div>
          )}
        </div>
      ) : null}
      {result ? (
        <div role="status" className="space-y-2 text-sm">
          <p>
            {t('Created workspace “{{name}}” with {{count}} conversations.', {
              name: result.workspace_name,
              count: result.conversation_count,
            })}
          </p>
          <button
            onClick={() => void selectWorkspace(result.workspace_id, '/chat')}
            className="inline-flex items-center gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
          >
            <FolderOpen size={14} />
            {t('Open workspace')}
          </button>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-[var(--destructive)]">
          {error}
        </p>
      ) : null}
    </div>
  )
}
