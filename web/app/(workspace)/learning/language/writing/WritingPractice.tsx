'use client'

import { type CSSProperties, type FormEvent, Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ClipboardPenLine, Minus, PanelRight, PenLine, Plus, SlidersHorizontal, SquareArrowRight, X } from 'lucide-react'
import { useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import type { SchemaAttempt, SchemaMaterial, SchemaTask, SchemaTaskInput } from '@/contracts/generated/api'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { randomUuid } from '@/lib/random-uuid'
import { isApiError } from '@/shared/api/errors'
import { IconButton } from '@/shared/ui/IconButton'
import { countDraftWords, writingApi } from './api'
import { WritingSheet } from './WritingSheet'
import { WritingCoach } from './WritingCoach'
import { WritingReferences } from './WritingReferences'
import { WritingSupportPanel, type WritingSupportTab } from './WritingSupportPanel'
import { WritingMarks } from './WritingMarks'
import { WritingPicker } from '../WritingPicker'
import type { RequestGuidance, StoredDraftReview, WritingGuidance, WritingMark, WritingMarkColor, WritingMarkUpdate, WritingSubmission, WritingTask } from './api'
import { browserStorage } from '@/shared/storage'
import { notifySessionsChanged } from '@/lib/session-events'
import styles from './writing-sheet.module.css'
import { templateSlots, type WritingRange } from './writing-ranges'
import { locateWritingMark } from './writing-marks'
import { cacheDraft, readCachedDraft, type CachedDraft, type WritingSaveState } from './writing-draft-cache'

const fieldClass = `${styles.textEntry} w-full rounded-md border border-input bg-background px-3 py-2`
const buttonClass = pageActionClass('secondary')
const minDraftFontSize = 13
const maxDraftFontSize = 25
const defaultDraftFontSize = 17
const draftFontSizeKey = 'deeptutor:writing-font-size'

function boundedDraftFontSize(size: number) {
  return Math.min(maxDraftFontSize, Math.max(minDraftFontSize, Math.round(size)))
}
const modeClass = 'grid content-start justify-items-start gap-2 rounded-xl border border-border p-4 text-start transition-colors hover:border-primary/60 hover:bg-muted/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-60'
const shortcuts = [
  ['undo', 'Ctrl+Z / ⌘Z'],
  ['redo', 'Ctrl+Y / ⌘⇧Z'],
  ['save', 'Ctrl+S / ⌘S'],
  ['proofread', 'Ctrl+Enter / ⌘Enter'],
] as const
const cefrGroups = [
  { label: 'languageWriting.cefrBasic', levels: ['A1', 'A2'] },
  { label: 'languageWriting.cefrIndependent', levels: ['B1', 'B2'] },
  { label: 'languageWriting.cefrProficient', levels: ['C1', 'C2'] },
] as const

function readField(data: FormData, name: string) {
  return String(data.get(name) ?? '').trim()
}

/** Remove empty prompt lines while preserving intentional line breaks. */
function readPromptField(data: FormData, name: string) {
  return String(data.get(name) ?? '')
    .split(/\r?\n/u)
    .map(line => line.trim())
    .filter(Boolean)
    .join('\n')
}

export function WritingPractice({ workspaceId }: { workspaceId: string }) {
  const { t } = useTranslation()
  const router = useRouter()
  const [draftFontSize, setDraftFontSize] = useState(() => {
    const stored = browserStorage.readRaw('local', draftFontSizeKey)
    return stored && Number.isFinite(Number(stored)) ? boundedDraftFontSize(Number(stored)) : defaultDraftFontSize
  })
  const [fontSizeInput, setFontSizeInput] = useState<string>()
  const api = useMemo(() => writingApi(workspaceId), [workspaceId])
  const searchParams = useSearchParams()
  const requestedTaskId = searchParams.get('task')
  const requestedMode = searchParams.get('mode')
  const handledTaskId = useRef<string | null | undefined>(undefined)
  const handledMode = useRef<string | null>(null)
  const [materials, setMaterials] = useState<SchemaMaterial[]>([])
  const [tasks, setTasks] = useState<WritingTask[]>([])
  const [task, setTask] = useState<WritingTask>()
  const [attempt, setAttempt] = useState<SchemaAttempt>()
  const [submissions, setSubmissions] = useState<WritingSubmission[]>([])
  const [reviews, setReviews] = useState<StoredDraftReview[]>([])
  const [guidanceHistory, setGuidanceHistory] = useState<WritingGuidance[]>([])
  const [draft, setDraft] = useState('')
  const [selection, setSelection] = useState<WritingRange>()
  const [supportTab, setSupportTab] = useState<WritingSupportTab>('references')
  const [marks, setMarks] = useState<WritingMark[]>([])
  const [markBusy, setMarkBusy] = useState(false)
  const markRequest = useRef(false)
  const locatedMarks = useMemo(() => marks.map(mark => ({ ...mark, range: locateWritingMark(mark, draft) })), [marks, draft])
  const slots = useMemo(() => templateSlots(draft), [draft])
  const [locatedRange, setLocatedRange] = useState<WritingRange>()
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyToolbar, setHistoryToolbar] = useState<HTMLDivElement | null>(null)
  const [toolbarActions, setToolbarActions] = useState<HTMLDivElement | null>(null)
  const [saveState, setSaveState] = useState<WritingSaveState>('idle')
  const [recoverableDraft, setRecoverableDraft] = useState<CachedDraft>()
  const currentAttempt = useRef<SchemaAttempt | undefined>(undefined)
  const currentDraft = useRef('')
  const saveQueue = useRef<Promise<void>>(Promise.resolve())
  const saveFailures = useRef(0)
  const [analyzedSelection, setAnalyzedSelection] = useState<{
    attemptId: string; text: string; start: number; end: number
  }>()
  const [busy, setBusy] = useState(true)
  const [ready, setReady] = useState(false)
  const [loadKey, setLoadKey] = useState(0)
  const [error, setError] = useState('')
  const [dialogStep, setDialogStep] = useState<'mode' | 'prompt' | null>(
    () => requestedTaskId || requestedMode === 'free' ? null : requestedMode === 'prompt' ? 'prompt' : 'mode',
  )
  const [promptType, setPromptType] = useState('custom')
  const [promptLevel, setPromptLevel] = useState('')
  const taskDialogRef = useRef<HTMLDialogElement>(null)
  const promptTitleRef = useRef<HTMLInputElement>(null)
  const editorRef = useRef<HTMLTextAreaElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const toolbarRef = useRef<HTMLDivElement>(null)
  const shouldFocusEditor = useRef(false)
  const dirty = attempt !== undefined && draft !== attempt.draft_text

  function changeFontSize(size: number) {
    if (!Number.isFinite(size)) return
    const boundedSize = boundedDraftFontSize(size)
    setDraftFontSize(boundedSize)
    setFontSizeInput(undefined)
    browserStorage.writeRaw('local', draftFontSizeKey, String(boundedSize))
  }

  function commitFontSize(value: string) {
    if (value.trim()) changeFontSize(Number(value))
    setFontSizeInput(undefined)
  }

  useEffect(() => {
    const toolbar = toolbarRef.current
    const root = rootRef.current
    if (!toolbar || !root) return
    const update = () => root.style.setProperty('--writing-toolbar-height', `${toolbar.offsetHeight}px`)
    update()
    const observer = new ResizeObserver(update)
    observer.observe(toolbar)
    return () => observer.disconnect()
  }, [toolbarActions])

  useEffect(() => {
    if (!locatedRange) return
    const timeout = window.setTimeout(() => setLocatedRange(undefined), 2400)
    return () => window.clearTimeout(timeout)
  }, [locatedRange])

  function focusDraft(range?: WritingRange, selectRange = false) {
    const editor = editorRef.current
    if (!editor) return
    editor.focus({ preventScroll: true })
    if (!range) {
      editor.scrollIntoView({ block: 'start' })
      return
    }
    editor.setSelectionRange(range.start, selectRange ? range.end : range.start)
    setLocatedRange({ ...range })
    requestAnimationFrame(() => {
      editor.parentElement?.querySelector('[data-writing-selection]')?.scrollIntoView({ block: 'center' })
    })
  }

  function revealDraft(range?: WritingRange) {
    if (!historyOpen) {
      focusDraft(range)
      return
    }
    setHistoryOpen(false)
    requestAnimationFrame(() => focusDraft(range))
  }

  function nextTemplateSlot() {
    const editor = editorRef.current
    if (!editor) return
    const next = slots.find(slot => slot.start > editor.selectionStart) ?? slots[0]
    if (next) focusDraft(next, true)
  }

  const persistDraft = useCallback((id: string, text: string): Promise<SchemaAttempt> => {
    const save = saveQueue.current.then(async () => {
      const base = currentAttempt.current
      if (!base || base.id !== id) throw new Error('Writing task changed')
      if (base.draft_text === text) {
        saveFailures.current = 0
        setSaveState('idle')
        return base
      }
      setSaveState('saving')
      try {
        const saved = await api.saveDraft(id, { text, version: base.draft_version, word_count: countDraftWords(text) })
        if (currentAttempt.current?.id === id) {
          currentAttempt.current = saved
          setAttempt(saved)
          saveFailures.current = 0
          cacheDraft(saved, currentDraft.current, true)
          setSaveState('idle')
        }
        notifySessionsChanged()
        return saved
      } catch (err) {
        if (currentAttempt.current?.id === id) {
          const conflict = isApiError(err) && err.status === 409
          saveFailures.current = currentDraft.current !== text ? 0
            : isApiError(err) && !err.retryable ? 3 : saveFailures.current + 1
          setSaveState(conflict ? 'conflict' : 'failed')
        }
        throw err
      }
    })
    saveQueue.current = save.then(() => undefined, () => undefined)
    return save
  }, [api])

  useEffect(() => {
    if (!attempt || !dirty || busy || saveState === 'saving' || saveState === 'conflict' || saveFailures.current >= 3) return
    const delay = saveState === 'failed' ? 1200 * 2 ** saveFailures.current : 1200
    const timer = window.setTimeout(() => {
      if (currentAttempt.current?.id === attempt.id && currentDraft.current === draft) {
        void persistDraft(attempt.id, draft).catch(() => {})
      }
    }, delay)
    return () => window.clearTimeout(timer)
  }, [attempt, busy, dirty, draft, persistDraft, saveState])

  function changeDraft(text: string) {
    currentDraft.current = text
    setSelection(undefined)
    setLocatedRange(undefined)
    if (currentAttempt.current) cacheDraft(currentAttempt.current, text)
    if (saveState === 'failed') {
      saveFailures.current = 0
      setSaveState('idle')
    }
    setDraft(text)
  }

  const requestGuidance: RequestGuidance = async (id, data) => {
    const saved = await persistDraft(id, data.text)
    const item = await api.guidance(id, { ...data, draft_version: saved.draft_version })
    if (currentAttempt.current?.id === id) {
      setGuidanceHistory(history => [item, ...history.filter(saved => saved.id !== item.id)])
    }
    notifySessionsChanged()
    return item
  }

  useEffect(() => {
    let active = true
    Promise.all([api.materials(), api.tasks()]).then(([items, exercises]) => {
      if (!active) return
      setMaterials(items)
      setTasks(exercises)
      setReady(true)
    }).catch(() => {
      if (active) setError('languageWriting.loadError')
    }).finally(() => {
      if (active) setBusy(false)
    })
    return () => { active = false }
  }, [api, loadKey])

  useEffect(() => {
    if (!ready || busy || handledTaskId.current === requestedTaskId) return
    // The app router can publish search params one render after the URL changes.
    if (new URL(window.location.href).searchParams.get('task') !== requestedTaskId) return
    handledTaskId.current = requestedTaskId
    if ((task?.id ?? null) === requestedTaskId) return
    const selected = tasks.find(item => item.id === requestedTaskId)
    void run(async () => {
      try {
        if (attempt) await persistDraft(attempt.id, currentDraft.current)
        if (selected) {
          await loadTask(selected, false)
        } else {
          setTask(undefined)
          setSupportTab('references')
          setMarks([])
          setAttempt(undefined)
          currentAttempt.current = undefined
          currentDraft.current = ''
          setDraft('')
          setSubmissions([])
          setReviews([])
          setGuidanceHistory([])
          setRecoverableDraft(undefined)
          setDialogStep('mode')
          if (requestedTaskId && new URL(window.location.href).searchParams.get('task') === requestedTaskId) {
            writeTaskUrl(null)
          }
        }
      } catch (err) {
        if (new URL(window.location.href).searchParams.get('task') === requestedTaskId) {
          writeTaskUrl(task?.id ?? null)
        }
        throw err
      }
    })
  // Reconcile record links, including navigation between records on this page.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, busy, requestedTaskId])

  useEffect(() => {
    const dialog = taskDialogRef.current
    if (!ready || !dialog) return
    if (dialogStep === null && dialog.open) dialog.close()
    if (dialogStep && !dialog.open) dialog.showModal()
    if (dialogStep === 'prompt') promptTitleRef.current?.focus()
  }, [dialogStep, ready])

  useEffect(() => {
    if (!busy && !dialogStep && attempt && shouldFocusEditor.current) {
      shouldFocusEditor.current = false
      editorRef.current?.focus()
    }
  }, [attempt, busy, dialogStep])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await action()
      return true
    } catch (err) {
      setError(isApiError(err) && err.status === 409
        ? 'languageWriting.conflict'
        : 'languageWriting.actionError')
      return false
    } finally {
      setBusy(false)
    }
  }

  async function addMaterial(text: string, customTitle?: string) {
    const firstLine = Array.from(text.split(/\r?\n/, 1)[0].trim())
    const title = customTitle?.trim() || (firstLine.length > 60 ? firstLine.slice(0, 60).join('') + '…' : firstLine.join(''))
    let material: SchemaMaterial | undefined
    await run(async () => {
      const item = await api.createMaterial({ title, text })
      material = item
      setMaterials(items => [item, ...items])
    })
    return material
  }

  async function removeMaterial(id: string) {
    return run(async () => {
      await api.removeMaterial(id)
      const detach = (item: WritingTask) => item.material_id === id
        ? { ...item, material_id: null, material_snapshot: null }
        : item
      setMaterials(items => items.filter(item => item.id !== id))
      setTask(item => item && detach(item))
      setTasks(items => items.map(detach))
    })
  }

  async function changeTaskMaterial(materialId: string | null) {
    if (!task || (task.material_id ?? null) === materialId) return true
    return run(async () => {
      const updated = await api.setTaskMaterial(task.id, materialId)
      setTasks(items => items.map(item => item.id === updated.id ? updated : item))
      setTask(item => item?.id === updated.id ? updated : item)
    })
  }

  async function addTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (dirty) return
    const fields = new FormData(event.currentTarget)
    await createTask({
      title: readField(fields, 'title'),
      instructions: readPromptField(fields, 'instructions'),
      target_language: readField(fields, 'target_language'),
      level: (promptLevel || null) as SchemaTask['level'],
      task_type: promptType as SchemaTask['task_type'],
    })
  }

  async function createTask(data: SchemaTaskInput) {
    await run(async () => {
      if (currentAttempt.current) await persistDraft(currentAttempt.current.id, currentDraft.current)
      const item = await api.createTask(data)
      setTasks(items => [item, ...items])
      await loadTask(item, false)
      writeTaskUrl(item.id, true)
      notifySessionsChanged()
    })
  }

  useEffect(() => {
    if (!ready || busy || requestedMode !== 'free' || handledMode.current === requestedMode) return
    handledMode.current = requestedMode
    void createTask({
      title: t('languageWriting.freeMode'),
      instructions: t('languageWriting.freeInstructions'),
      target_language: t('languageWriting.detectLanguage'),
      task_type: 'free',
    })
  // The mode query is a one-shot handoff from the language-learning chooser.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, busy, requestedMode])

  function startFreeWriting() {
    void createTask({
      title: t('languageWriting.freeMode'),
      instructions: t('languageWriting.freeInstructions'),
      target_language: t('languageWriting.detectLanguage'),
      task_type: 'free',
    })
  }

  function closeTaskDialog() {
    setError('')
    // The mode dialog is opened automatically for the standalone writing
    // entrypoint. Closing it should leave that entrypoint instead of
    // revealing an empty writing sheet with no task selected.
    if (dialogStep === 'mode' && !task && !requestedTaskId) {
      router.push('/learning/language')
      return
    }
    setDialogStep(dialogStep === 'prompt' ? 'mode' : null)
  }

  function writeTaskUrl(id: string | null, push = false) {
    handledTaskId.current = id
    const url = new URL(window.location.href)
    if (id) url.searchParams.set('task', id)
    else url.searchParams.delete('task')
    const path = `${url.pathname}${url.search}${url.hash}`
    // Let Next.js synchronize the new URL with its search-param state.
    if (push) window.history.pushState(null, '', path)
    else window.history.replaceState(null, '', path)
  }

  async function loadTask(item: WritingTask, updateUrl = true, recoveryDraft?: CachedDraft) {
    await saveQueue.current
    const current = await api.openAttempt(item.id)
    const [history, checks, guidance, loadedMarks] = await Promise.all([
      api.submissions(current.id), api.reviews(current.id), api.guidanceHistory(current.id), api.marks(current.id),
    ])
    const recovery = readCachedDraft(current.id)
    const cached = recoveryDraft ?? recovery?.draft
    const divergent = cached && cached.text !== current.draft_text
    const resume = divergent && recovery?.fromSession && cached.version === current.draft_version && !recoveryDraft
    const text = resume ? cached.text : current.draft_text
    if (updateUrl) writeTaskUrl(item.id)
    shouldFocusEditor.current = true
    setHistoryOpen(false)
    setTask(item)
    currentAttempt.current = current
    currentDraft.current = text
    setAttempt(current)
    setDraft(text)
    setSelection(undefined)
    setSupportTab('coach')
    setLocatedRange(undefined)
    setSaveState('idle')
    saveFailures.current = 0
    setRecoverableDraft(divergent && !resume ? cached : undefined)
    if (!divergent) cacheDraft(current, current.draft_text)
    setSubmissions(history)
    setReviews(checks)
    setGuidanceHistory(guidance)
    setMarks(loadedMarks)
    const latest = guidance.find(entry => entry.mode !== 'evaluation')
    const start = latest?.selection_start
    setAnalyzedSelection(latest?.selection && latest.draft_text === text && start != null
      ? { attemptId: current.id, text, start, end: start + latest.selection.length }
      : undefined)
    setDialogStep(null)
  }

  function openTask(item: WritingTask) {
    void run(async () => {
      await saveQueue.current
      const current = currentAttempt.current
      const recovery = current && currentDraft.current !== current.draft_text
        ? { text: currentDraft.current, version: current.draft_version } : recoverableDraft
      await loadTask(item, true, recovery)
    })
  }

  async function save(submit: boolean, note = '') {
    if (!attempt) return false
    return run(async () => {
      const current = await persistDraft(attempt.id, currentDraft.current)
      if (submit) {
        const item = await api.submit(current.id, {
          submission_id: randomUuid(),
          draft_version: current.draft_version,
          note,
        })
        setSubmissions(items => [item, ...items.filter(saved => saved.id !== item.id)])
      }
      notifySessionsChanged()
    })
  }

  async function rename(title: string) {
    if (!task) return false
    return run(async () => {
      const updated = await api.renameTask(task.id, title)
      setTask(updated)
      setTasks(items => items.map(item => item.id === updated.id ? updated : item))
      notifySessionsChanged()
    })
  }

  function closeSupportDrawer() {
    const panel = document.getElementById('writing-support')
    if (panel instanceof HTMLDialogElement && panel.matches(':modal')) panel.close()
  }

  function openCoach() {
    setSelection(undefined)
    setSupportTab('coach')
    const panel = document.getElementById('writing-support')
    if (panel instanceof HTMLDialogElement && !panel.open) panel.showModal()
    requestAnimationFrame(() => {
      panel?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus({ preventScroll: true })
    })
  }

  async function mutateMark(action: (attemptId: string) => Promise<void>) {
    if (!attempt || markRequest.current) return
    const id = attempt.id
    markRequest.current = true
    setMarkBusy(true)
    setError('')
    try {
      await action(id)
    } catch (err) {
      if (currentAttempt.current?.id === id) {
        setError(isApiError(err) && err.status === 409 ? 'languageWriting.conflict' : 'languageWriting.markError')
      }
    } finally {
      markRequest.current = false
      setMarkBusy(false)
    }
  }

  function addMark(range: WritingRange, color: WritingMarkColor) {
    void mutateMark(async id => {
      const text = currentDraft.current
      const same = locatedMarks.find(mark => mark.range?.start === range.start && mark.range.end === range.end)
      setSelection(undefined)
      const editor = editorRef.current
      editor?.focus({ preventScroll: true })
      editor?.setSelectionRange(range.end, range.end)
      const mark = same
        ? await api.updateMark(id, same.id, { color })
        : await api.createMark(id, { ...range, id: randomUuid(), color, draft_version: (await persistDraft(id, text)).draft_version })
      if (currentAttempt.current?.id === id) {
        setMarks(items => same ? items.map(item => item.id === mark.id ? mark : item) : [mark, ...items])
        setSupportTab('marks')
      }
    })
  }

  function updateMark(markId: string, update: WritingMarkUpdate) {
    void mutateMark(async id => {
      const mark = await api.updateMark(id, markId, update)
      if (currentAttempt.current?.id === id) setMarks(items => items.map(item => item.id === markId ? mark : item))
    })
  }

  function removeMark(markId: string) {
    void mutateMark(async id => {
      await api.removeMark(id, markId)
      if (currentAttempt.current?.id === id) setMarks(items => items.filter(item => item.id !== markId))
    })
  }

  const supportPanel = (
    <WritingSupportPanel key={attempt?.id ?? 'new'}
      active={supportTab} onActiveChange={setSupportTab}
      onReturnToDraft={attempt ? () => revealDraft() : undefined}
      coach={attempt ? (
        <WritingCoach attempt={attempt} draft={draft} viewingHistory={historyOpen || busy}
          editorRef={editorRef} requestGuidance={requestGuidance} onDraftChange={changeDraft}
          selection={selection} onOpenCoach={openCoach} onRevealDraft={closeSupportDrawer}
          onMark={addMark}
          history={guidanceHistory.filter(item => item.mode !== 'evaluation')}
          onAnalyzeSelection={(start, end) => setAnalyzedSelection({ attemptId: attempt.id, text: draft, start, end })} />
      ) : null}
      marks={attempt ? <WritingMarks marks={locatedMarks} pending={markBusy} onUpdate={updateMark} onRemove={removeMark}
        onLocate={range => { closeSupportDrawer(); revealDraft(range) }} /> : undefined}
      references={<WritingReferences task={task} materials={materials} busy={busy}
        onAddMaterial={addMaterial} onRemoveMaterial={removeMaterial} onSelectMaterial={changeTaskMaterial} />}
    />
  )

  return (
    <div ref={rootRef} className="grid gap-4">
      {error && (!ready || !dialogStep) && <p role="alert" className="text-destructive">{t(error)}</p>}
      {!ready && (busy ? <p role="status">{t('languageWriting.loading')}</p> : (
        <button type="button" className={buttonClass} onClick={() => {
          setBusy(true)
          setError('')
          setLoadKey(key => key + 1)
        }}>{t('languageWriting.retry')}</button>
      ))}
      {ready && (
        <>
        <div ref={toolbarRef} role="group" aria-label={t('languageWriting.toolbar')}
          className="sticky top-0 z-30 flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-border bg-background px-1 py-1.5">
          <button type="button" className={buttonClass}
            disabled={busy || dirty} aria-haspopup="dialog" onClick={() => {
              setError('')
              setDialogStep('mode')
            }}>
            <Plus size={15} aria-hidden />{t('languageWriting.newDraft')}
          </button>
          <div ref={setToolbarActions} className="flex min-w-0 max-w-full flex-wrap items-center gap-2 empty:hidden" />
          {slots.length > 0 && (
            <button type="button" className={buttonClass} disabled={historyOpen} onClick={nextTemplateSlot}>
              <SquareArrowRight size={15} aria-hidden />{t('languageWriting.nextTemplateSlot')}
            </button>
          )}
          <button type="button" className={`${buttonClass} lg:hidden`} aria-haspopup="dialog" onClick={() => {
            const panel = document.getElementById('writing-support')
            if (panel instanceof HTMLDialogElement && !panel.open) panel.showModal()
          }}><PanelRight size={15} aria-hidden />{t('languageWriting.supportTabs')}</button>
          <details className="relative ms-auto" onKeyDown={event => {
            if (event.key !== 'Escape' || !event.currentTarget.open) return
            event.currentTarget.open = false
            event.currentTarget.querySelector('summary')?.focus()
          }} onBlur={event => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) event.currentTarget.open = false
          }}>
            <summary className={`${buttonClass} cursor-pointer list-none [&::-webkit-details-marker]:hidden`}>
              <SlidersHorizontal size={15} aria-hidden />{t('languageWriting.displayTools')}
            </summary>
            <div className="absolute end-0 top-full z-20 mt-2 grid w-max max-w-[calc(100vw-2rem)] gap-3 rounded-xl border border-border bg-popover p-3 text-xs text-popover-foreground shadow-lg">
            <div role="group" aria-label={t('languageWriting.fontSize')}
              className="flex items-center gap-0.5">
              <span className="me-auto font-medium">{t('languageWriting.fontSize')}</span>
              <IconButton size="sm" label={t('languageWriting.decreaseFontSize')}
                icon={<Minus size={14} aria-hidden />} disabled={draftFontSize <= minDraftFontSize}
                onClick={() => changeFontSize(draftFontSize - 2)} />
              <label className="flex items-center gap-0.5 rounded-md bg-muted/60 px-1.5 py-0.5 tabular-nums">
                <input type="number" min={minDraftFontSize} max={maxDraftFontSize} step={1}
                  aria-label={t('languageWriting.fontSize')}
                  value={fontSizeInput ?? draftFontSize}
                  onChange={event => setFontSizeInput(event.target.value)}
                  onBlur={event => commitFontSize(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      commitFontSize(event.currentTarget.value)
                    }
                  }}
                  className={`${styles.textEntry} w-9 appearance-none bg-transparent text-center font-medium [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none`} />
                <span aria-hidden className="text-muted-foreground">px</span>
              </label>
              <IconButton size="sm" label={t('languageWriting.increaseFontSize')}
                icon={<Plus size={14} aria-hidden />} disabled={draftFontSize >= maxDraftFontSize}
                onClick={() => changeFontSize(draftFontSize + 2)} />
            </div>
              <div className="border-t border-border pt-3">
              <p className="mb-2 font-medium">{t('languageWriting.shortcuts')}</p>
              <dl className="grid grid-cols-[auto_auto] items-center gap-x-4 gap-y-2">
                {shortcuts.map(([action, keys]) => (
                  <Fragment key={action}>
                    <dt>{t(`languageWriting.shortcut.${action}`)}</dt>
                    <dd><kbd className="rounded border border-border bg-background px-1.5 py-0.5">{keys}</kbd></dd>
                  </Fragment>
                ))}
              </dl>
              </div>
            </div>
          </details>
          <div ref={setHistoryToolbar} className="empty:hidden" />
        </div>
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_clamp(14rem,24vw,19rem)]"
          style={{ '--writing-font-size': `${draftFontSize / 16}rem` } as CSSProperties}>
            {task && attempt ? (
              <WritingSheet
                key={attempt.id}
                draftFontSize={draftFontSize}
                toolbar={toolbarActions} historyToolbar={historyToolbar}
                historyOpen={historyOpen} onHistoryChange={open => {
                  setHistoryOpen(open)
                  if (open) setSelection(undefined)
                }} onLocateQuote={range => focusDraft(range)}
                task={task} attempt={attempt} draft={draft} submissions={submissions} supportPanel={supportPanel}
                reviews={reviews.filter(item => item.attempt_id === attempt.id)} busy={busy} dirty={dirty}
                analyzedSelection={locatedRange ?? (analyzedSelection?.attemptId === attempt.id && analyzedSelection.text === draft
                  ? analyzedSelection : undefined)}
                editorRef={editorRef} onChange={changeDraft} onSave={() => { void save(false) }}
                onSelectionChange={setSelection} slots={slots} onSelectSlot={range => focusDraft(range, true)}
                marks={locatedMarks}
                saveState={saveState}
                onRestoreDraft={recoverableDraft ? () => {
                  changeDraft(recoverableDraft.text)
                  setRecoverableDraft(undefined)
                } : undefined}
                evaluationHistory={guidanceHistory.filter(item => item.mode === 'evaluation')}
                onSubmit={note => save(true, note)} onReload={() => openTask(task)} requestFeedback={async (id, refresh) => {
                  const feedback = await api.feedback(id, refresh)
                  if (currentAttempt.current?.id === attempt.id) {
                    setSubmissions(items => items.map(item => item.id === id ? { ...item, feedback } : item))
                  }
                  return feedback
                }}
                onRename={rename} requestComparison={api.compareSubmission}
                onAddressSuggestion={async (guidanceId, index, addressed) => {
                  const updated = await api.setSuggestionAddressed(attempt.id, guidanceId, index, addressed)
                  if (currentAttempt.current?.id === attempt.id) {
                    setGuidanceHistory(items => items.map(item => item.id === updated.id ? updated : item))
                  }
                }}
                requestGuidance={requestGuidance} requestReview={api.reviewDraft} requestIgnoreAnnotation={api.ignoreReviewAnnotation} onReviewed={item => {
                  if (currentAttempt.current?.id !== item.attempt_id) return
                  setReviews(items => items.some(saved => saved.id === item.id)
                    ? items.map(saved => saved.id === item.id ? item : saved)
                    : [item, ...items])
                  notifySessionsChanged()
                }}
              />
            ) : (
              <>
              <section className={styles.sheet} aria-labelledby="empty-writing-draft">
                <header className={styles.header}>
                  <h2 id="empty-writing-draft" className="font-serif text-2xl">{t('languageWriting.draft')}</h2>
                </header>
                <textarea
                  className={styles.editor}
                  aria-labelledby="empty-writing-draft"
                  placeholder={t('languageWriting.chooseModeToWrite')}
                  disabled
                />
              </section>
              {supportPanel}
              </>
            )}
          <dialog
            ref={taskDialogRef}
            aria-labelledby={dialogStep === 'mode' ? 'writing-mode-title' : 'new-writing-task-title'}
            className="fixed inset-0 m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-xl overflow-y-auto rounded-2xl border border-border bg-card text-card-foreground shadow-xl backdrop:bg-[var(--overlay)]"
            onCancel={event => {
              event.preventDefault()
              if (!busy) closeTaskDialog()
            }}
          >
            {dialogStep === 'mode' && (
              <div className="p-5 sm:p-7">
                <div className="mb-5 flex items-center justify-between gap-3">
                  <h2 id="writing-mode-title" className="font-serif text-2xl">{t('languageWriting.chooseMode')}</h2>
                  <button type="button" className={buttonClass} aria-label={t('Close')} disabled={busy}
                    onClick={closeTaskDialog}>
                    <X size={16} aria-hidden />
                  </button>
                </div>
                {error && <p role="alert" className="mb-3 text-sm text-destructive">{t(error)}</p>}
                <div className="grid gap-3 sm:grid-cols-2">
                  <button type="button" disabled={busy} onClick={startFreeWriting}
                    className={modeClass}>
                    <span className={styles.modeIcon}><PenLine size={19} aria-hidden /></span>
                    <span className="font-medium">{t('languageWriting.freeMode')}</span>
                    <span className="text-sm text-muted-foreground">{t('languageWriting.freeInstructions')}</span>
                  </button>
                  <button type="button" disabled={busy} onClick={() => {
                    setError('')
                    setPromptType('custom')
                    setPromptLevel('')
                    setDialogStep('prompt')
                  }} className={modeClass}>
                    <span className={styles.modeIcon}><ClipboardPenLine size={19} aria-hidden /></span>
                    <span className="font-medium">{t('languageWriting.promptMode')}</span>
                    <span className="text-sm text-muted-foreground">{t('languageWriting.promptModeDescription')}</span>
                  </button>
                </div>
              </div>
            )}
            {dialogStep === 'prompt' && (
              <form className="p-5 sm:p-7" onSubmit={addTask}>
                {error && <p role="alert" className="mb-3 text-sm text-destructive">{t(error)}</p>}
                <h2 id="new-writing-task-title" className="mb-5 font-serif text-2xl">
                  {t('languageWriting.addTask')}
                </h2>
                <fieldset disabled={busy || dirty} className="grid gap-4">
                  <label>
                    {t('languageWriting.title')}
                    <input ref={promptTitleRef} className={fieldClass} name="title" required maxLength={200} />
                  </label>
                  <label>
                    {t('languageWriting.targetLanguage')}
                    <input className={fieldClass} name="target_language" required maxLength={80} />
                  </label>
                  <label>
                    {t('languageWriting.instructions')}
                    <textarea className={fieldClass} name="instructions" required maxLength={20000} rows={3} />
                  </label>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="grid min-w-0 content-start gap-1.5">
                      <span>{t('languageWriting.taskType')}</span>
                      <WritingPicker value={promptType} onChange={setPromptType}
                        floating
                        ariaLabel={t('languageWriting.taskType')} placeholder={t('languageWriting.custom')}
                        items={['custom', 'scenario', 'rewrite'].map(type => ({
                          value: type, label: t(`languageWriting.${type}`),
                        }))} />
                    </div>
                    <div className="grid min-w-0 content-start gap-1.5">
                      <span>{t('languageWriting.level')}</span>
                      <WritingPicker value={promptLevel} onChange={setPromptLevel}
                        floating
                        ariaLabel={t('languageWriting.level')} placeholder={t('languageWriting.noLevel')}
                        describedBy="writing-level-help"
                        items={[
                          { value: '', label: t('languageWriting.noLevel') },
                          ...cefrGroups.flatMap(({ label, levels }) =>
                            levels.map(level => ({ value: level, label: level, detail: t(label) }))),
                        ]} />
                      <p id="writing-level-help" className="text-xs leading-relaxed text-muted-foreground">
                        {t('languageWriting.levelHelp')}
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button className={pageActionClass()}>{t('languageWriting.saveTask')}</button>
                    <button type="button" className={buttonClass} onClick={() => {
                      setError('')
                      setDialogStep('mode')
                    }}>
                      {t('languageWriting.backToModes')}
                    </button>
                  </div>
                </fieldset>
              </form>
            )}
          </dialog>
        </div>
        </>
      )}
    </div>
  )
}
