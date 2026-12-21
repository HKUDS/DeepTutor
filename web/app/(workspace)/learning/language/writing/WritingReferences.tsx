'use client'

import { useState, type FormEvent } from 'react'
import { ClipboardPaste, Plus, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { SchemaMaterial, SchemaTask } from '@/contracts/generated/api'
import { IconButton } from '@/shared/ui/IconButton'
import { Button } from '@/shared/ui/Button'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { WritingPicker } from './WritingPicker'
import styles from './writing-sheet.module.css'

export function WritingReferences({ task, materials, busy, onAddMaterial, onRemoveMaterial }: {
  task?: SchemaTask
  materials: SchemaMaterial[]
  busy: boolean
  onAddMaterial: (text: string, title?: string) => Promise<SchemaMaterial | undefined>
  onRemoveMaterial: (id: string) => Promise<boolean>
}) {
  const { t } = useTranslation()
  const [adding, setAdding] = useState(false)
  const [text, setText] = useState('')
  const [title, setTitle] = useState('')
  const [confirmId, setConfirmId] = useState<string>()
  const [selectedId, setSelectedId] = useState(task?.material_id ?? '')
  const selected = materials.find(item => item.id === selectedId) ?? materials[0]

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !text.trim()) return
    const item = await onAddMaterial(text.trim(), title.trim() || undefined)
    if (!item) return
    setSelectedId(item.id)
    setText('')
    setTitle('')
    setAdding(false)
  }

  return (
    <div className="grid gap-3">
      {selected && (
        <>
          <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-1">
            <WritingPicker items={materials.map(item => ({ value: item.id, label: item.title }))}
              value={selected.id} onChange={id => { setSelectedId(id); setConfirmId(undefined) }}
              ariaLabel={t('languageWriting.chooseReference')} placeholder={t('languageWriting.none')} />
            <IconButton label={t('languageWriting.removeMaterial')} disabled={busy}
              icon={<Trash2 size={15} aria-hidden />} onClick={() => setConfirmId(selected.id)} />
          </div>
          {confirmId === selected.id && (
            <div className="grid gap-2 rounded-lg border border-border p-3 text-sm">
              <p>{t('languageWriting.removeMaterialConfirm')}</p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="danger" disabled={busy} onClick={async () => {
                  if (await onRemoveMaterial(selected.id)) setConfirmId(undefined)
                }}>{t('languageWriting.removeMaterial')}</Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => setConfirmId(undefined)}>
                  {t('Cancel')}
                </Button>
              </div>
            </div>
          )}
          <div className="max-h-[42vh] overflow-y-auto whitespace-pre-wrap break-words border-s-2 border-border ps-3 text-sm leading-relaxed" dir="auto">
            {selected.text}
          </div>
        </>
      )}
      {(!selected || adding) ? (
        <form onSubmit={save} className={`grid gap-3 ${selected ? 'border-t border-border pt-3' : ''}`}>
          <label className="grid gap-1.5 text-sm font-medium">
            {t('languageWriting.referenceTitle')}
            <input name="title" maxLength={200} dir="auto" value={title} autoFocus={adding} readOnly={busy}
              onChange={event => setTitle(event.target.value)}
              className={`${styles.textEntry} w-full rounded-lg border border-border bg-muted/25 px-3 py-2 text-sm font-normal text-foreground`} />
          </label>
          <label className="grid gap-1.5 text-sm font-medium">
            {t('languageWriting.pasteReference')}
            <textarea name="text" required maxLength={20000} rows={5} dir="auto" value={text} readOnly={busy}
              onChange={event => setText(event.target.value)}
              className={`${styles.textEntry} w-full resize-y rounded-lg border border-border bg-muted/25 px-3 py-2.5 text-sm font-normal leading-relaxed text-foreground`}
              placeholder={t('languageWriting.pasteReferencePlaceholder')} />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <button type="submit" className={pageActionClass('secondary')} disabled={busy || !text.trim()}>
              <ClipboardPaste size={14} aria-hidden />{t('languageWriting.saveMaterial')}
            </button>
            {selected && (
              <button type="button" className={pageActionClass('secondary')} disabled={busy} onClick={() => setAdding(false)}>
                {t('Cancel')}
              </button>
            )}
          </div>
        </form>
      ) : (
        <button type="button" className={`${pageActionClass('secondary')} justify-self-start`}
          onClick={() => setAdding(true)}>
          <Plus size={14} aria-hidden />{t('languageWriting.addReference')}
        </button>
      )}
    </div>
  )
}
