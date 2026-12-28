'use client'

import { PageContainer, PageHeader } from '@/components/layout/FeaturePage'
import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { ChevronUp, Database, Loader2, Pencil, Sparkles } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useAppShell } from '@/context/AppShellContext'
import { effectiveResponseLanguage } from '@/context/app-shell-storage'
import type { Book, BookDepth, BookProposal, BookSourceSummary } from '@/lib/book-types'
import type { TopicSourceInput } from '@/lib/learning-api'
import {
  catalogTranslate,
  useTopicSourceLibrary,
  hydrateTopicSource,
  toggleSourceSelection,
} from '@/hooks/useTopicSourceLibrary'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import {
  EMPTY_BOOK_DRAFT,
  bookDraftScope,
  clearProposalDraft,
  isEmptyBookDraft,
  readBookDraft,
  readProposalDraft,
  writeBookDraft,
  writeProposalDraft,
  type BookDraft,
} from '@/lib/book-draft'
import { fetchAuthStatus } from '@/lib/auth'
import { RECOVERY_PRINCIPAL_CHANGED, recoveryPrincipal } from '@/lib/recovery-principal'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { InlineAlert } from '@/shared/ui/InlineAlert'
import Tooltip from '@/shared/ui/Tooltip'
import BookRequestAlert from './BookRequestAlert'

/**
 * Languages a book can be written in, plus the request-driven default.
 *
 * Mirrors `_LANGUAGE_LABELS` in `deeptutor/services/prompt/language.py`, which
 * has always handled all of these — the picker offered only English and
 * Chinese, so everyone else got a book in a language they didn't ask for
 * (issue #471). Labels are endonyms: someone looking for their own language
 * scans for the word they'd write it in.
 */
const BOOK_LANGUAGES: Array<{ code: string; label: string }> = [
  { code: 'auto', label: 'Auto' },
  { code: 'en', label: 'English' },
  { code: 'zh', label: '简体中文' },
  { code: 'zh-tw', label: '繁體中文' },
  { code: 'ja', label: '日本語' },
  { code: 'ko', label: '한국어' },
  { code: 'es', label: 'Español' },
  { code: 'fr', label: 'Français' },
  { code: 'de', label: 'Deutsch' },
  { code: 'uk', label: 'Українська' },
  { code: 'ru', label: 'Русский' },
  { code: 'pt', label: 'Português' },
  { code: 'it', label: 'Italiano' },
  { code: 'tr', label: 'Türkçe' },
  { code: 'vi', label: 'Tiếng Việt' },
]

const DEPTH_OPTIONS: Array<{ value: BookDepth; label: string; hint: string }> = [
  {
    value: 'brief',
    label: 'Brief',
    hint: 'Roughly half the prose per chapter — a fast orientation.',
  },
  {
    value: 'standard',
    label: 'Standard',
    hint: 'The default balance of explanation, examples and practice.',
  },
  {
    value: 'deep',
    label: 'Deep',
    hint: 'Longer treatments with more worked detail. Takes noticeably longer.',
  },
]

function subscribeDraftScope(onChange: () => void) {
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange)
  return () => window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, onChange)
}

export interface BookCreatorProps {
  back?: ReactNode
  /** Leaves the form for the library; the draft stays. */
  onCancel?: () => void
  onCreate: (payload: {
    source_refs: TopicSourceInput[]
    user_intent: string
    chat_session_id: string
    chat_selections: Array<{ session_id: string; message_ids: number[] }>
    knowledge_bases: string[]
    notebook_refs: Array<Record<string, unknown>>
    question_categories: number[]
    question_entries: number[]
    language: string
    fallback_language: string
    depth: BookDepth
  }) => void | Promise<void>
  /** The draft was discarded, so what is known about sending it is moot. */
  onStartOver?: () => void
  /** Opens the library, where a proposal that got no answer may have landed. */
  onCheckBooks?: () => void
  /** A proposal request is running, possibly sent before this form opened. */
  loading?: boolean
  /** The draft being edited, when one was reopened from the library. */
  book?: Book | null
  proposal?: BookProposal | null
  onConfirmProposal?: (edited: BookProposal) => void | Promise<void>
  confirmLoading?: boolean
  /** The last request of this flow that failed, until the next attempt. */
  failure?: { step: 'create' | 'confirm'; error: unknown } | null
}

export default function BookCreator({
  back,
  onCancel,
  onCreate,
  onStartOver,
  onCheckBooks,
  loading = false,
  book = null,
  proposal = null,
  onConfirmProposal,
  confirmLoading = false,
  failure = null,
}: BookCreatorProps) {
  const { t } = useTranslation()
  const sourceTr = useMemo(() => catalogTranslate(t, false), [t])
  const { language: appLanguage } = useAppShell()
  const scope = useSyncExternalStore(subscribeDraftScope, bookDraftScope, () => null)
  const [draft, setDraft] = useState<BookDraft>(EMPTY_BOOK_DRAFT)
  const [draftNotice, setDraftNotice] = useState<'restored' | 'saved' | 'unsaved' | null>(null)
  const [draftOwner, setDraftOwner] = useState<string | null>(null)
  const [confirmingDiscard, setConfirmingDiscard] = useState(false)
  const { intent, language, depth } = draft
  // Reopening a book's own proposal is not the new-book form: it neither shows
  // nor overwrites what was being typed there.
  const draftScope = book ? null : scope
  if (draftScope && draftScope !== draftOwner) {
    setDraftOwner(draftScope)
    // Text typed before the account was known is newer than the saved draft;
    // text belonging to another account is not this one's to keep.
    if (draftOwner || isEmptyBookDraft(draft)) {
      const saved = readBookDraft(draftScope)
      setDraft(saved ?? EMPTY_BOOK_DRAFT)
      setDraftNotice(saved ? 'restored' : null)
    }
  }
  const updateDraft = (patch: Partial<BookDraft>) => {
    const next = { ...draft, ...patch }
    setDraft(next)
    if (book) return
    if (isEmptyBookDraft(next)) {
      if (draftScope) writeBookDraft(draftScope, next)
      setDraftNotice(null)
    } else {
      setDraftNotice(draftScope && writeBookDraft(draftScope, next) ? 'saved' : 'unsaved')
    }
  }
  // Only the browser can ask before a tab closes, and only an unsaved draft
  // is worth asking about.
  useEffect(() => {
    if (draftNotice !== 'unsaved') return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [draftNotice])
  const {
    library,
    loading: libraryLoading,
    candidates,
    childLists,
    loadChildren,
  } = useTopicSourceLibrary(sourceTr)
  const selected = useMemo(() => new Set(draft.sources.map(item => item.key)), [draft.sources])
  const toggleSource = (key: string) => {
    // Rows picked earlier may not be listed right now, so they count too.
    const known = new Map([...draft.sources, ...candidates].map(item => [item.key, item]))
    const next = toggleSourceSelection(selected, key, [...known.values()])
    updateDraft({ sources: [...next].flatMap(item => known.get(item) ?? []) })
  }
  const [sourceError, setSourceError] = useState<unknown>(null)
  const [preparing, setPreparing] = useState(false)
  const selectedKbs = new Set(
    draft.sources
      .filter(item => item.kind === 'knowledge_base')
      .map(item => item.sourceId)
  )
  const [editProposal, setEditProposal] = useState<BookProposal | null>(null)
  const [formCollapsed, setFormCollapsed] = useState(false)
  const [seenProposal, setSeenProposal] = useState<{ id: string | null; scope: string | null }>({
    id: null,
    scope: null,
  })
  const proposalId = proposal ? proposal.title || '_proposal_' : null
  if (proposalId !== seenProposal.id || scope !== seenProposal.scope) {
    setSeenProposal({ id: proposalId, scope })
    const saved = scope && book && proposal ? readProposalDraft(scope, book.id, proposal) : null
    if (proposalId !== seenProposal.id) {
      // Auto-collapse the form once a proposal first arrives (never overwrites
      // a manual expand later because we only fire on identity change).
      if (proposalId) setFormCollapsed(true)
      // A new proposal replaces the old one outright. Keeping the previous
      // edits would show text belonging to a proposal that no longer exists —
      // and confirming would submit it.
      setEditProposal(saved)
    } else {
      setEditProposal(seenProposal.scope ? saved : (editProposal ?? saved))
    }
  }
  const changeProposal = (edited: BookProposal) => {
    setEditProposal(edited)
    if (scope && book && proposal) writeProposalDraft(scope, book.id, proposal, edited)
  }
  const discardProposalEdits = () => {
    setEditProposal(null)
    if (scope && book) clearProposalDraft(scope, book.id)
  }

  const handleCreate = async () => {
    if (!intent.trim() || preparing || loading) return
    setPreparing(true)
    setSourceError(null)
    const account = recoveryPrincipal()
    const workspace = activeWorkspaceId()
    try {
      const source_refs = await Promise.all(
        draft.sources
          .map(saved => candidates.find(item => item.key === saved.key) ?? saved)
          .map(hydrateTopicSource)
      )
      // Reading the sources takes a while, and the request goes to whichever
      // account and workspace are current when it is sent.
      if (!recoveryPrincipal()) await fetchAuthStatus()
      const current = recoveryPrincipal()
      if (activeWorkspaceId() !== workspace || (account && current && current !== account)) return
      await onCreate({
        user_intent: intent,
        source_refs,
        depth,
        chat_session_id: '',
        chat_selections: [],
        knowledge_bases: Array.from(selectedKbs),
        notebook_refs: [],
        question_categories: [],
        question_entries: [],
        language,
        fallback_language: effectiveResponseLanguage(appLanguage),
      })
    } catch (err) {
      setSourceError(err)
    } finally {
      setPreparing(false)
    }
  }
  const currentProposal = editProposal || proposal
  const busy = loading || preparing
  const shownFailure = sourceError ? { step: 'create' as const, error: sourceError } : failure
  const confirmProposal = () => {
    if (currentProposal && !confirmLoading) void onConfirmProposal?.(currentProposal)
  }
  // Reopening a draft restores no local picker state, so ``selected`` is empty
  // even though the book does have inputs. Falling back to the book keeps the
  // collapsed header from claiming "No knowledge sources selected" directly
  // above a proposal that lists the sources it used (#2762 review).
  const savedSourceCount =
    (book?.knowledge_bases?.length || 0) + (book?.sources?.length || 0)
  const chipCount = selected.size || savedSourceCount
  const summaryChips = chipCount
    ? [{ icon: Database, label: t('{{count}} selected', { count: chipCount }) }]
    : []

  return (
    <PageContainer>
      {back && <div className="mb-5">{back}</div>}
      <PageHeader title={t('Create a new book')} description={t('Describe what you want to learn, then pick the knowledge sources to fuse into a structured, interactive book.')} />
      {shownFailure && (
        <BookRequestAlert
          title={t(
            shownFailure.step === 'create'
              ? 'Could not generate the proposal'
              : 'Could not build the outline'
          )}
          error={shownFailure.error}
          onRetry={shownFailure.step === 'create' ? () => void handleCreate() : confirmProposal}
          retrying={shownFailure.step === 'create' ? busy : confirmLoading}
          onCheckBooks={shownFailure.step === 'create' ? onCheckBooks : undefined}
        />
      )}
      {loading && (
        <InlineAlert className="mb-5">
          {t('Your proposal is being generated. You can visit other pages, but reloading this one loses track of it.')}
        </InlineAlert>
      )}
      <div className="space-y-5">

      <div className="dt-panel">
        <button
          type="button"
          onClick={() => setFormCollapsed(v => !v)}
          aria-expanded={!formCollapsed}
          className="flex w-full items-center justify-between gap-3 rounded-t-[18px] px-5 py-3.5 text-left transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.025)]"
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-[var(--foreground)]">
                {formCollapsed ? t('Inputs') : t('Configure inputs')}
              </span>
              {formCollapsed && intent.trim() && (
                <span className="truncate text-xs text-[var(--muted-foreground)]">
                  · {clip(intent, 90)}
                </span>
              )}
            </div>
            {formCollapsed && (
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                {summaryChips.length === 0 ? (
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    {t('No knowledge sources selected')}
                  </span>
                ) : (
                  summaryChips.map((chip, i) => (
                    <span
                      key={i}
                      className="inline-flex items-center gap-1 rounded-full bg-[var(--primary)]/10 px-2 py-0.5 text-[11px] font-medium text-[var(--primary)]"
                    >
                      <chip.icon className="h-3 w-3" />
                      {chip.label}
                    </span>
                  ))
                )}
              </div>
            )}
          </div>
          <span className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-[var(--muted-foreground)]">
            {formCollapsed ? (
              <>
                <Pencil className="h-3 w-3" />
                {t('Edit')}
              </>
            ) : (
              <ChevronUp className="h-3.5 w-3.5" />
            )}
          </span>
        </button>

        {!formCollapsed && (
          <fieldset disabled={busy} className="min-w-0 space-y-4 px-5 pb-5">
            {draftNotice === 'restored' && (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]"
              >
                {t('Draft restored')}
                <button
                  type="button"
                  onClick={() => setConfirmingDiscard(true)}
                  className="rounded-md px-2 py-1 font-medium underline-offset-2 hover:text-[var(--foreground)] hover:underline"
                >
                  {t('Start over')}
                </button>
              </div>
            )}
            <label className="block">
              <span className="text-xs font-semibold uppercase tracking-[0.16em] text-[var(--muted-foreground)]">
                {t('Learning intent')}
              </span>
              <textarea
                value={intent}
                onChange={e => updateDraft({ intent: e.target.value })}
                onKeyDown={e => {
                  if (e.key !== 'Enter' || !(e.metaKey || e.ctrlKey) || e.nativeEvent.isComposing)
                    return
                  e.preventDefault()
                  void handleCreate()
                }}
                aria-keyshortcuts="Control+Enter Meta+Enter"
                rows={5}
                placeholder={t(
                  'e.g. Build intuition for transformer attention with derivations and exercises.'
                )}
                className="dt-soft-input mt-1.5 w-full resize-none rounded-xl bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] outline-none"
              />
            </label>

            <SourcesStep
              library={library}
              loading={libraryLoading}
              selected={selected}
              onToggle={toggleSource}
              childLists={childLists}
              onExpand={loadChildren}
            />

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-4">
                <label className="text-xs text-[var(--muted-foreground)]">
                  {t('Language')}{' '}
                  <select
                    value={language}
                    onChange={e => {
                      updateDraft({ language: e.target.value })
                    }}
                    className="dt-soft-input ml-1 rounded-md bg-[var(--background)] px-1.5 py-0.5 text-xs text-[var(--foreground)] outline-none"
                  >
                    {BOOK_LANGUAGES.map(option => (
                      <option key={option.code} value={option.code}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>

                <div className="flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]">
                  {t('Depth')}
                  <div className="inline-flex rounded-[8px] bg-[rgb(var(--dt-ink,55_53_47)/0.06)] p-[3px] text-[11px]">
                    {DEPTH_OPTIONS.map(option => (
                      <Tooltip key={option.value} label={t(option.hint)}>
                        <button
                          type="button"
                          onClick={() => updateDraft({ depth: option.value })}
                          aria-pressed={depth === option.value}
                          className={`rounded-[6px] px-2 py-0.5 font-medium transition-colors ${
                            depth === option.value
                              ? 'bg-[var(--background)] text-[var(--foreground)] shadow-[0_0_0_1px_rgb(15_15_15/0.04),0_1px_2px_rgb(15_15_15/0.08)]'
                              : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                          }`}
                        >
                          {t(option.label)}
                        </button>
                      </Tooltip>
                    ))}
                  </div>
                </div>
              </div>
              <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
              {onCancel && (
                <button
                  type="button"
                  onClick={onCancel}
                  className="rounded-xl px-4 py-2 text-sm font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                >
                  {t('Cancel')}
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleCreate()}
                disabled={busy || !intent.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
              >
                {busy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {t('Generate proposal')}
              </button>
              </div>
            </div>
            {draftNotice === 'saved' && (
              <p className="text-right text-xs text-[var(--muted-foreground)]">{t('Draft saved')}</p>
            )}
            {draftNotice === 'unsaved' && (
              <p role="status" className="text-right text-xs text-[var(--muted-foreground)]">
                {t('This browser could not save the draft. It will be lost if you leave this page.')}
              </p>
            )}
          </fieldset>
        )}
      </div>

      {currentProposal && onConfirmProposal && (
        <div className="space-y-4 rounded-[18px] bg-[rgb(var(--dt-ink,55_53_47)/0.028)] p-5">
          <div>
            <h2 className="text-base font-semibold text-[var(--foreground)]">{t('Proposal')}</h2>
            <p className="text-xs text-[var(--muted-foreground)]">
              {t('Edit anything below, then confirm to generate the chapter spine.')}
            </p>
          </div>
          <ProposalForm
            proposal={currentProposal}
            onChange={changeProposal}
            selectedKbs={Array.from(selectedKbs)}
            savedKbs={book?.knowledge_bases}
            savedSources={book?.sources}
          />
          <div className="flex flex-wrap justify-end gap-2">
            {editProposal && (
              <button
                type="button"
                onClick={discardProposalEdits}
                disabled={confirmLoading}
                className="rounded-xl px-4 py-2 text-sm font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-50"
              >
                {t('Discard changes')}
              </button>
            )}
            <button
              type="button"
              onClick={confirmProposal}
              disabled={confirmLoading}
              className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
            >
              {confirmLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              {t('Confirm proposal & build spine')}
            </button>
          </div>
        </div>
      )}
      </div>
      <ConfirmDialog
        open={confirmingDiscard}
        title={t('Discard this draft?')}
        confirmLabel={t('Discard')}
        tone="danger"
        onCancel={() => setConfirmingDiscard(false)}
        onConfirm={() => {
          setConfirmingDiscard(false)
          updateDraft(EMPTY_BOOK_DRAFT)
          onStartOver?.()
        }}
      >
        {t('This clears what you entered and cannot be undone.')}
      </ConfirmDialog>
    </PageContainer>
  )
}

// ─── helpers ───────────────────────────────────────────────────────────

function clip(text: string, n: number): string {
  if (!text) return ''
  const t = text.replace(/\s+/g, ' ').trim()
  return t.length <= n ? t : t.slice(0, n) + '…'
}

function ProposalForm({
  proposal,
  onChange,
  selectedKbs,
  savedKbs,
  savedSources,
}: {
  proposal: BookProposal
  onChange: (p: BookProposal) => void
  selectedKbs: string[]
  /** KBs already recorded on the book. Reopening a draft restores no local
   *  picker state, so without this the form claims the book has no sources. */
  savedKbs?: string[]
  /** Non-KB sources (notes, chats, documents) the book was created from.
   *  Without these the form could only ever list knowledge bases, so a book
   *  built from notes claimed it would rely on general knowledge (#2762). */
  savedSources?: BookSourceSummary[]
}) {
  const { t } = useTranslation()
  const effectiveKbs = selectedKbs.length > 0 ? selectedKbs : (savedKbs ?? [])
  const usableSources = (savedSources ?? []).filter(source => Boolean(source.label))
  const hasAnySource = effectiveKbs.length > 0 || usableSources.length > 0
  const update = (patch: Partial<BookProposal>) => onChange({ ...proposal, ...patch })
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Title')}
        </span>
        <input
          value={proposal.title}
          onChange={e => update({ title: e.target.value })}
          className="dt-soft-input mt-1 w-full rounded-lg bg-[var(--background)] outline-none px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Description')}
        </span>
        <textarea
          value={proposal.description}
          onChange={e => update({ description: e.target.value })}
          rows={3}
          className="dt-soft-input mt-1 w-full resize-none rounded-lg bg-[var(--background)] outline-none px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Scope')}
        </span>
        <input
          value={proposal.scope}
          onChange={e => update({ scope: e.target.value })}
          className="dt-soft-input mt-1 w-full rounded-lg bg-[var(--background)] outline-none px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Target level')}
        </span>
        <input
          value={proposal.target_level}
          onChange={e => update({ target_level: e.target.value })}
          className="dt-soft-input mt-1 w-full rounded-lg bg-[var(--background)] outline-none px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Estimated chapters')}
        </span>
        <input
          type="number"
          min={2}
          max={12}
          value={proposal.estimated_chapters}
          onChange={e => update({ estimated_chapters: Number(e.target.value) || 0 })}
          className="dt-soft-input mt-1 w-full rounded-lg bg-[var(--background)] outline-none px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <div className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Sources used')}
        </span>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {!hasAnySource ? (
            <span className="text-xs italic text-[var(--muted-foreground)]">
              {t('No knowledge bases selected. The book will rely on general knowledge.')}
            </span>
          ) : (
            <>
              {effectiveKbs.map(kb => (
                <span
                  key={`kb:${kb}`}
                  className="inline-flex items-center gap-1 rounded-full bg-[rgb(var(--dt-ink,55_53_47)/0.06)] px-2.5 py-0.5 text-[11px] text-[var(--foreground)]"
                >
                  <Database className="h-3 w-3" />
                  {kb}
                </span>
              ))}
              {usableSources.map((source, index) => (
                <span
                  // Include the kind and the index: the same source id can
                  // appear under more than one kind, and a bare id collides.
                  key={`src:${source.kind || ''}:${source.source_id || index}:${index}`}
                  title={
                    source.available === false
                      ? t('Selected, but could not be read when this book was created.')
                      : undefined
                  }
                  className={
                    source.available === false
                      ? 'inline-flex items-center rounded-full bg-[rgb(var(--dt-ink,55_53_47)/0.04)] px-2.5 py-0.5 text-[11px] text-[var(--muted-foreground)] line-through'
                      : 'inline-flex items-center rounded-full bg-[rgb(var(--dt-ink,55_53_47)/0.06)] px-2.5 py-0.5 text-[11px] text-[var(--foreground)]'
                  }
                >
                  {source.label}
                </span>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
