'use client'

import { type ChangeEvent, type FormEvent, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { SchemaDocumentSummaryResponse, SchemaMaterial } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { isApiError } from '@/shared/api/errors'
import type { writingApi } from './api'
import { WritingSelect } from './WritingSelect'

const fieldClass = 'w-full rounded-md border border-input bg-background px-3 py-2'
const buttonClass = pageActionClass('secondary')

export function MaterialImports({ api, onImport, busy = false }: {
  api: ReturnType<typeof writingApi>
  onImport: (material: SchemaMaterial) => void | Promise<void>
  busy?: boolean
}) {
  const { t } = useTranslation()
  const [documents, setDocuments] = useState<SchemaDocumentSummaryResponse[]>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const docxInput = useRef<HTMLInputElement>(null)
  const docxLanguage = useRef<HTMLInputElement>(null)

  async function run(action: () => Promise<void>) {
    setPending(true)
    setError('')
    try {
      await action()
    } catch (err) {
      setError(isApiError(err) && err.status !== 404 ? err.message : t('Import failed.'))
    } finally {
      setPending(false)
    }
  }

  function importWord(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget
    const file = input.files?.[0]
    if (!file || pending || busy) return
    const data = new FormData()
    data.set('file', file)
    const language = docxLanguage.current?.value.trim()
    if (language) data.set('language', language)
    input.value = ''

    void run(async () => {
      await onImport(await api.importDocx(data))
      if (docxLanguage.current) docxLanguage.current.value = ''
    })
  }

  function importNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const language = String(data.get('language') ?? '').trim()
    void run(async () => {
      await onImport(await api.importCoWriter({
        document_id: String(data.get('document_id')),
        language: language || null,
      }))
      form.reset()
    })
  }

  return (
    <div className="grid gap-3 border-t border-border pt-3">
      <fieldset disabled={pending || busy} className="grid gap-2">
        <label>{t('languageWriting.materialLanguage')}
          <input ref={docxLanguage} className={fieldClass} maxLength={80} />
        </label>
        <input ref={docxInput} type="file" accept=".docx" hidden onChange={importWord} />
        <button type="button" className={buttonClass} onClick={() => docxInput.current?.click()}>
          {t('Import Word')}
        </button>
      </fieldset>
      <form onSubmit={importNote}>
        <fieldset disabled={pending || busy} className="grid gap-2">
          <button type="button" className={buttonClass}
            onClick={() => void run(async () => setDocuments(await api.documents()))}>
            {t('Co-Writer drafts')}
          </button>
          {documents?.length === 0 && <p>{t('No documents found to process')}</p>}
          {documents && documents.length > 0 && (
            <>
              <label className="grid min-w-0 gap-1.5">{t('Co-Writer drafts')}
                <WritingSelect name="document_id" defaultValue="" required>
                  <option value="">{t('languageWriting.none')}</option>
                  {documents.map(doc => (
                    <option key={doc.id} value={doc.id}>{doc.title || t('Untitled Co-Writer Document')}</option>
                  ))}
                </WritingSelect>
              </label>
              <label>{t('languageWriting.materialLanguage')}<input className={fieldClass} name="language" maxLength={80} /></label>
              <button className={buttonClass}>{t('Import')}</button>
            </>
          )}
        </fieldset>
      </form>
      {pending && <p role="status">{t('Importing…')}</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </div>
  )
}
