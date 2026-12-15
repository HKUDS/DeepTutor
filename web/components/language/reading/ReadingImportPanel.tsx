'use client'

import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { FileText, Library, Link as LinkIcon, Upload } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { LearningErrorState } from '@/components/learning/LearningShell'
import { readingApi, type LibraryMaterial, type ReadingDocument } from '@/lib/language-reading-api'
import styles from './reading.module.css'

const tabs = [
  { id: 'file', label: 'englishReading.fileTab', icon: Upload },
  { id: 'url', label: 'englishReading.urlTab', icon: LinkIcon },
  { id: 'text', label: 'englishReading.textTab', icon: FileText },
  { id: 'library', label: 'englishReading.libraryTab', icon: Library },
] as const
type Tab = (typeof tabs)[number]['id']
const formats = ['txt', 'md', 'pdf', 'epub', 'docx']

export function ReadingImportPanel({
  onImported,
  disabled,
}: {
  onImported: (doc: ReadingDocument) => void
  disabled: boolean
}) {
  const { t } = useTranslation()
  const id = useId()
  const [tab, setTab] = useState<Tab>('file')
  const [file, setFile] = useState<File | null>(null)
  const [url, setUrl] = useState('')
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [goal, setGoal] = useState('')
  const [library, setLibrary] = useState<LibraryMaterial[] | null>(null)
  const [material, setMaterial] = useState('')
  const [reload, setReload] = useState(0)
  const [libraryError, setLibraryError] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (tab !== 'library') return
    const controller = new AbortController()
    readingApi
      .library(controller.signal)
      .then(rows => {
        if (!controller.signal.aborted) {
          setLibrary(rows)
          setLibraryError('')
        }
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setLibraryError(err.message)
      })
    return () => controller.abort()
  }, [tab, reload])

  function choose(next: Tab) {
    setTab(next)
    setError('')
  }
  function tabKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const targets: Record<string, number> = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }
    const target = targets[event.key]
    if (target === undefined) return
    event.preventDefault()
    choose(tabs[target].id)
    document.getElementById(id + '-tab-' + tabs[target].id)?.focus()
  }
  function pickFile(next: File | null) {
    if (next && !formats.some(ext => next.name.toLowerCase().endsWith('.' + ext))) {
      setFile(null)
      setError(t('englishReading.unsupportedFile'))
    } else {
      setFile(next)
      setError('')
    }
  }

  const ready = {
    file: !!file,
    url: !!url.trim(),
    text: !!title.trim() && !!text.trim(),
    library: !libraryError && library?.some(row => row.material_id === material),
  }[tab]

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (disabled || !ready || busy) return
    setBusy(true)
    setError('')
    try {
      let doc: ReadingDocument
      switch (tab) {
        case 'file':
          if (!file) return
          doc = await readingApi.upload(file, goal)
          setFile(null)
          if (picker.current) picker.current.value = ''
          break
        case 'url':
          doc = await readingApi.importUrl(url.trim(), goal)
          setUrl('')
          break
        case 'text':
          doc = await readingApi.importText(title.trim(), text.trim(), goal)
          setTitle('')
          setText('')
          break
        case 'library':
          doc = await readingApi.importLibrary(material, goal)
          setMaterial('')
          break
      }
      onImported(doc)
      setGoal('')
    } catch (err) {
      const message = (err as Error).message
      setError(
        tab === 'url' && message.includes('private/loopback host')
          ? t('englishReading.publicUrlRequired')
          : message
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className={styles.importPanel} aria-labelledby={id + '-heading'}>
      <h2 id={id + '-heading'} className="font-serif text-2xl font-semibold">
        {t('englishReading.importHeading')}
      </h2>
      <div
        role="tablist"
        aria-label={t('englishReading.importSource')}
        className={styles.importTabs}
      >
        {tabs.map(({ id: name, label, icon: Icon }, index) => (
          <button
            type="button"
            key={name}
            role="tab"
            id={id + '-tab-' + name}
            aria-controls={id + '-panel'}
            aria-selected={tab === name}
            tabIndex={tab === name ? 0 : -1}
            disabled={busy}
            onClick={() => choose(name)}
            onKeyDown={e => tabKey(e, index)}
          >
            <Icon size={15} aria-hidden />
            {t(label)}
          </button>
        ))}
      </div>
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="grid min-w-0 gap-4">
          <div
            role="tabpanel"
            id={id + '-panel'}
            aria-labelledby={id + '-tab-' + tab}
            className="grid gap-3"
          >
            {tab === 'file' && (
              <label
                className={styles.dropZone}
                onDragOver={e => e.preventDefault()}
                onDrop={e => {
                  e.preventDefault()
                  if (!busy) pickFile(e.dataTransfer.files[0] ?? null)
                }}
              >
                <Upload size={25} aria-hidden />
                <span>{file?.name ?? t('englishReading.chooseFile')}</span>
                <small>{formats.join(', ').toUpperCase()}</small>
                <input
                  ref={picker}
                  type="file"
                  aria-label={t('englishReading.chooseFile')}
                  accept={formats.map(ext => '.' + ext).join(',')}
                  onChange={e => pickFile(e.target.files?.[0] ?? null)}
                  className="sr-only"
                />
              </label>
            )}
            {tab === 'url' && (
              <label className={styles.field}>
                {t('englishReading.articleUrl')}
                <input
                  type="url"
                  required
                  maxLength={2083}
                  className={styles.input}
                  value={url}
                  onChange={e => setUrl(e.target.value)}
                />
              </label>
            )}
            {tab === 'text' && (
              <>
                <label className={styles.field}>
                  {t('englishReading.materialTitle')}
                  <input
                    required
                    maxLength={300}
                    className={styles.input}
                    value={title}
                    onChange={e => setTitle(e.target.value)}
                  />
                </label>
                <label className={styles.field}>
                  {t('englishReading.englishText')}
                  <textarea
                    required
                    maxLength={1000000}
                    rows={5}
                    className={styles.input}
                    value={text}
                    onChange={e => setText(e.target.value)}
                  />
                </label>
              </>
            )}
            {tab === 'library' &&
              (libraryError ? (
                <LearningErrorState
                  message={libraryError}
                  onRetry={() => {
                    setLibraryError('')
                    setLibrary(null)
                    setReload(n => n + 1)
                  }}
                />
              ) : library === null ? (
                <p role="status">{t('Loading…')}</p>
              ) : library.length === 0 ? (
                <p className={styles.emptyLibrary}>{t('englishReading.libraryEmpty')}</p>
              ) : (
                <label className={styles.field}>
                  {t('englishReading.chooseSource')}
                  <select
                    required
                    className={styles.input}
                    value={material}
                    onChange={e => setMaterial(e.target.value)}
                  >
                    <option value="">{t('englishReading.chooseSource')}</option>
                    {library.map(item => (
                      <option key={item.material_id} value={item.material_id}>
                        {item.title}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
          </div>
          <div className={styles.importFooter}>
            <label className={styles.field}>
              {t('englishReading.optionalGoal')}
              <input
                className={styles.input}
                value={goal}
                maxLength={2000}
                onChange={e => setGoal(e.target.value)}
                placeholder={t('englishReading.goalHint')}
              />
            </label>
            <Button type="submit" loading={busy} disabled={!ready || disabled}>
              {t(busy ? 'englishReading.preparing' : 'englishReading.addMaterial')}
            </Button>
          </div>
          {error && <LearningErrorState message={error} />}
        </fieldset>
      </form>
    </section>
  )
}
