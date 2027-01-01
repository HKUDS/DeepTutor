'use client'

import type { LearningOrigin } from '@/lib/learning-library'
import { apiFetch, apiUrl } from '@/lib/api'
import { scopedUrl } from '@/lib/workspace-scope'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { SUBAGENT_KB_TYPE } from '@/lib/knowledge-helpers'
import type { TopicSourceInput, TopicSourceKind } from '@/lib/learning-api'
import { listNotebookEntries } from '@/lib/notebook-api'
import { listPartnerGroups, listPartnerGroupSessions } from '@/lib/partner-groups-api'
import { getPartnerSessions, listPartners } from '@/lib/partners-api'

export type SourceCandidateKind = Exclude<TopicSourceKind, 'goal'>

/**
 * A row that only exists to be opened: a question-bank category, a study
 * partner, a partner group. It holds no text of its own — its children do —
 * so it renders without a checkbox and never enters the selection.
 */
export type SourceContainerKind = 'category' | 'partner' | 'partner_group_root'

export interface SourceCandidate extends LearningOrigin {
  key: string
  kind: SourceCandidateKind | SourceContainerKind
  sourceId: string
  label: string
  detail: string
  available: boolean
  /**
   * False for a container row — one that is opened rather than chosen. The
   * selection and the hydration both skip these, so a partner or a category
   * can never travel to the server as a material.
   */
  selectable?: boolean
  /** Whether opening this row fetches a child list. */
  expandable?: boolean
  /**
   * Prompt context carried from the listing that produced this row, so
   * hydration does not re-fetch what the list already showed. Only the
   * outline generator reads it; tutoring reads the real text server-side.
   */
  excerpt?: string
  /**
   * For a `file` candidate, the knowledge base it lives in.
   *
   * Both halves are needed to read it: the KB resolves access, the path
   * resolves the document inside it. `parentKey` is what lets selecting a
   * whole library and one of its files be mutually exclusive.
   */
  kbName?: string
  path?: string
  parentKey?: string
}

export interface SourceLibrary {
  books: SourceCandidate[]
  notebooks: SourceCandidate[]
  knowledgeBases: SourceCandidate[]
  /** Past conversations — what the learner has already worked through. */
  chats: SourceCandidate[]
  /** Questions from every workspace, each carrying its origin. */
  questionSets: SourceCandidate[]
  /** The question bank is searched and paged by the server, unlike the other kinds. */
  questionPage?: {
    /** The search `questionSets` answers; null until a first page lands. */
    query: string | null
    /** Questions matching `query`, including those not loaded yet. */
    matches: number
    /** Every question in the bank, whatever the search. Undefined while unknown. */
    total?: number
    hasMore: boolean
    loading: boolean
    search: (query: string) => void
    more: () => void
  }
  /** Co-Writer drafts — the learner's own writing on the subject. */
  drafts: SourceCandidate[]
  /** Study partners and partner groups; their transcripts load on open. */
  partners: SourceCandidate[]
  failures: string[]
  /**
   * Library fields whose request has not settled yet. Each kind lands on its
   * own, so a ready knowledge base is selectable while a large question bank
   * is still loading. Absent on a fully-resolved library built by hand.
   */
  loadingKinds?: string[]
}

/** What one expandable row's child list is doing right now. */
export interface SourceChildren {
  candidates: SourceCandidate[]
  loading: boolean
  error: string
}

/** @deprecated Kept as the old name for {@link SourceChildren}. */
export type KnowledgeBaseFiles = SourceChildren

const EMPTY_LIBRARY: SourceLibrary = {
  books: [],
  notebooks: [],
  knowledgeBases: [],
  chats: [],
  questionSets: [],
  drafts: [],
  partners: [],
  failures: [],
}

//: Entries listed under one question-bank category.
const MAX_CATEGORY_ENTRIES = 50

/** A library field, also used as the picker's tab key. */
type SourceField =
  | 'books'
  | 'notebooks'
  | 'knowledgeBases'
  | 'chats'
  | 'questionSets'
  | 'drafts'
  | 'partners'

/** The dashboard source-library endpoint kinds, in fetch order. */
type SourceRequestKind = 'books' | 'notebooks' | 'knowledge' | 'chats' | 'practice' | 'drafts'

const SOURCE_REQUEST_KINDS: SourceRequestKind[] = [
  'books',
  'notebooks',
  'knowledge',
  'chats',
  'practice',
  'drafts',
]

const KIND_FIELD: Record<SourceRequestKind, SourceField> = {
  books: 'books',
  notebooks: 'notebooks',
  knowledge: 'knowledgeBases',
  chats: 'chats',
  practice: 'questionSets',
  drafts: 'drafts',
}

const SOURCE_FIELDS: SourceField[] = [
  'books',
  'notebooks',
  'knowledgeBases',
  'chats',
  'questionSets',
  'drafts',
  'partners',
]

//: Every field starts out loading; each clears as its own request settles.
const INITIAL_LIBRARY: SourceLibrary = { ...EMPTY_LIBRARY, loadingKinds: [...SOURCE_FIELDS] }

//: `query`, `offset` and `total` describe the rows on screen, never a request
//: still in flight or one that failed.
const INITIAL_QUESTION_PAGE = { query: null as string | null, offset: 0, total: 0, loading: false }

type Translate = (cn: string, en: string, vars?: Record<string, string | number>) => string

/**
 * Chinese keeps its inline text; every other language looks the English text up
 * in its catalog. Callers used to pass i18next's `t` here, which read the
 * Chinese text as the key and showed English even in Chinese.
 */
export function catalogTranslate(
  t: (key: string, vars?: Record<string, string | number>) => string,
  zh: boolean
): Translate {
  return (cn, en, vars) =>
    zh ? cn.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(vars?.[name] ?? '')) : t(en, vars)
}

function questionCandidate(row: Record<string, unknown>, tr: Translate): SourceCandidate {
  return { key: JSON.stringify([row.content_workspace_id ?? '', 'question_bank', row.id]), kind: 'question_bank', sourceId: String(row.id), label: String(row.question || tr('未命名', 'Untitled')), detail: '', excerpt: String(row.question || ''), content_workspace_id: String(row.content_workspace_id ?? ''), content_workspace_name: String(row.content_workspace_name ?? ''), available: row.available !== false && !row.unreadable }
}

export function useTopicSourceLibrary(tr: Translate) {
  const [library, setLibrary] = useState<SourceLibrary>(INITIAL_LIBRARY)
  const [loading, setLoading] = useState(true)
  const [questionPage, setQuestionPage] = useState(INITIAL_QUESTION_PAGE)
  const [questionTotal, setQuestionTotal] = useState<{ epoch: number; count?: number }>({ epoch: 0 })
  const [questionSeen, setQuestionSeen] = useState<Record<string, SourceCandidate>>({})
  const questionEpoch = useRef(0)
  // The search last asked for; null after a failure, so asking again retries.
  const wantedQuestions = useRef<string | null>('')
  // An unsearched answer knows the size of the bank even when a newer search
  // has replaced its rows. Only a newer unsearched answer may correct it.
  const noteQuestionTotal = useCallback((epoch: number, count: number | undefined) => {
    setQuestionTotal(previous => (epoch < previous.epoch ? previous : { epoch, count }))
  }, [])
  const loadQuestions = useCallback(async (query: string, offset = 0) => {
    const epoch = ++questionEpoch.current
    wantedQuestions.current = query
    setQuestionPage(previous => ({ ...previous, loading: true }))
    try {
      const params = new URLSearchParams({ search: query, offset: String(offset), limit: '50' })
      const value = await sourceRequest<{ items: Record<string, unknown>[]; total: number }>(`/api/dashboard/source-library/practice?${params}`)
      if (!query) noteQuestionTotal(epoch, value.total)
      if (epoch !== questionEpoch.current) return
      const rows = value.items.map(row => questionCandidate(row, tr))
      setQuestionSeen(previous => ({ ...previous, ...Object.fromEntries(rows.map(row => [row.key, row])) }))
      setLibrary(previous => ({ ...previous, loadingKinds: (previous.loadingKinds ?? []).filter(kind => kind !== 'questionSets'), questionSets: offset ? [...previous.questionSets, ...rows.filter(row => !previous.questionSets.some(old => old.key === row.key))] : rows, failures: previous.failures.filter(value => value !== 'practice') }))
      setQuestionPage({ query, offset: offset + rows.length, total: value.total, loading: false })
    } catch {
      if (epoch !== questionEpoch.current) return
      // A failed "Load more" leaves its rows in place, and they still answer the search.
      if (!offset) wantedQuestions.current = null
      setLibrary(previous => ({ ...previous, loadingKinds: (previous.loadingKinds ?? []).filter(kind => kind !== 'questionSets'), failures: [...new Set([...previous.failures, 'practice'])] }))
      setQuestionPage(previous => ({ ...previous, loading: false }))
    }
  }, [noteQuestionTotal, tr])
  const searchQuestions = useCallback((text: string) => {
    const query = text.trim()
    // Coming back to the tab must not throw away the pages already loaded.
    if (query !== wantedQuestions.current) void loadQuestions(query)
  }, [loadQuestions])
  const moreQuestions = useCallback(() => {
    if (!questionPage.loading && questionPage.query !== null) void loadQuestions(questionPage.query, questionPage.offset)
  }, [loadQuestions, questionPage])

  useEffect(() => {
    let disposed = false
    const questionVersion = ++questionEpoch.current
    wantedQuestions.current = ''
    setQuestionPage(INITIAL_QUESTION_PAGE)
    setQuestionTotal({ epoch: questionVersion })
    setQuestionSeen({})
    setLibrary(INITIAL_LIBRARY)
    setLoading(true)

    const candidate = (
      row: Record<string, unknown>,
      kind: SourceCandidateKind,
      id: unknown,
      label: unknown,
      detail: unknown = ''
    ): SourceCandidate => ({
      key: JSON.stringify([row.content_workspace_id ?? '', kind, id]),
      kind,
      sourceId: String(id),
      label: String(label || tr('未命名', 'Untitled')),
      detail: String(detail || ''),
      content_workspace_id: String(row.content_workspace_id ?? ''),
      content_workspace_name: String(row.content_workspace_name || ''),
      available: row.available !== false && !row.unreadable,
    })

    const mapRows = (
      kind: SourceRequestKind,
      items: Record<string, unknown>[]
    ): SourceCandidate[] => {
      switch (kind) {
        case 'books':
          return items.map(row => candidate(row, 'book', row.id, row.title))
        case 'notebooks':
          return items.map(row => candidate(row, 'notebook', row.id, row.name))
        case 'knowledge':
          return items
            .filter(
              row => (row.metadata as Record<string, unknown> | undefined)?.type !== SUBAGENT_KB_TYPE
            )
            .map(row => ({
              ...candidate(row, 'knowledge_base', row.id || row.name, row.name),
              expandable: true,
            }))
        case 'chats':
          return items.map(row => ({
            ...candidate(row, 'chat', row.session_id, row.title),
            excerpt: String(row.last_message || ''),
          }))
        case 'practice':
          return items.map(row => questionCandidate(row, tr))
        case 'drafts':
          return items.map(row => ({
            ...candidate(row, 'cowriter', row.id, row.title),
            excerpt: String(row.preview || ''),
          }))
      }
    }

    // Each kind lands in its own slice as its request settles, so a ready
    // knowledge base is selectable while a large question bank is still loading
    // (or has failed) instead of waiting on the slowest kind.
    const land = (field: SourceField, rows: SourceCandidate[], failure?: string) => {
      if (disposed) return
      setLibrary(previous => {
        const next: SourceLibrary = {
          ...previous,
          loadingKinds: (previous.loadingKinds ?? []).filter(kind => kind !== field),
          failures:
            failure && !previous.failures.includes(failure)
              ? [...previous.failures, failure]
              : previous.failures,
        }
        next[field] = rows
        return next
      })
    }

    const tasks: Promise<void>[] = SOURCE_REQUEST_KINDS.map(kind =>
      sourceRequest<{ items: Record<string, unknown>[]; unavailable_workspaces: string[]; total?: number }>(
        `/api/dashboard/source-library/${kind}`
      )
        .then(value => {
          if (disposed) return
          if (kind === 'practice') {
            noteQuestionTotal(questionVersion, value.total)
            if (questionVersion !== questionEpoch.current) return
          }
          const rows = mapRows(kind, value.items)
          if (kind === 'practice') {
            setQuestionPage({ query: '', offset: rows.length, total: value.total ?? rows.length, loading: false })
            setQuestionSeen(Object.fromEntries(rows.map(row => [row.key, row])))
          }
          land(KIND_FIELD[kind], rows, value.unavailable_workspaces.length ? kind : undefined)
        })
        .catch(() => {
          if (kind === 'practice') {
            // A newer search owns the list now; this failure must not empty it.
            if (questionVersion !== questionEpoch.current) return
            wantedQuestions.current = null
          }
          land(KIND_FIELD[kind], [], kind)
        })
    )

    tasks.push(
      Promise.all([listPartners().catch(() => []), listPartnerGroups().catch(() => [])]).then(
        ([partners, groups]) =>
          land('partners', [
            ...partners.map(row => ({
              key: `partner:${row.partner_id}`,
              kind: 'partner' as const,
              sourceId: row.partner_id,
              label: row.name,
              detail: '',
              available: true,
              selectable: false,
              expandable: true,
            })),
            ...groups.map(row => ({
              key: `partner_group_root:${row.group_id}`,
              kind: 'partner_group_root' as const,
              sourceId: row.group_id,
              label: row.name,
              detail: '',
              available: true,
              selectable: false,
              expandable: true,
            })),
          ])
      )
    )

    // The aggregate still reports when everything has settled, for callers that
    // gate on the whole library; the per-field slices above are already usable.
    Promise.allSettled(tasks).then(() => {
      if (!disposed) setLoading(false)
    })

    return () => {
      disposed = true
      questionEpoch.current += 1
    }
  }, [noteQuestionTotal, tr])

  // Child lists are fetched per row, only when the learner opens one: a
  // workspace with a dozen libraries, categories and partners would otherwise
  // pay for every listing to answer a question about one of them.
  const [childLists, setChildLists] = useState<Record<string, SourceChildren>>({})

  const loadChildren = useCallback(
    async (candidate: SourceCandidate) => {
      const parentKey = candidate.key
      setChildLists(previous =>
        previous[parentKey]?.candidates.length
          ? previous
          : {
              ...previous,
              [parentKey]: { candidates: [], loading: true, error: '' },
            }
      )
      try {
        const listed = await fetchChildren(candidate, tr)
        setChildLists(previous => ({
          ...previous,
          [parentKey]: { loading: false, error: '', candidates: listed },
        }))
      } catch (reason) {
        setChildLists(previous => ({
          ...previous,
          [parentKey]: {
            candidates: [],
            loading: false,
            error:
              reason instanceof Error
                ? reason.message
                : tr('无法读取列表', 'Could not load the list'),
          },
        }))
      }
    },
    [tr]
  )

  const candidates = useMemo(
    () =>
      [
        ...library.books,
        ...library.notebooks,
        ...library.knowledgeBases,
        ...library.chats,
        ...Object.values(questionSeen),
        ...library.drafts,
        ...library.partners,
        ...Object.values(childLists).flatMap(entry => entry.candidates),
        // Containers are opened, never chosen — keeping them out here means
        // neither the selection nor hydration has to know about them.
      ].filter(candidate => candidate.selectable !== false),
    [library, childLists, questionSeen]
  )
  return { library: { ...library, questionPage: { query: questionPage.query, matches: questionPage.total, total: questionTotal.count, hasMore: questionPage.offset < questionPage.total, loading: questionPage.loading, search: searchQuestions, more: moreQuestions } }, loading, candidates, childLists, loadChildren }
}

/** One expandable row's children, by kind. Throws so the caller can show why. */
async function fetchChildren(
  candidate: SourceCandidate,
  tr: Translate
): Promise<SourceCandidate[]> {
  const parentKey = candidate.key
  if (candidate.kind === 'knowledge_base') {
    const kbName = candidate.sourceId
    const { files: listed } = await sourceRequest<{
      files: import('@/features/knowledge/model/types').KnowledgeBaseFile[]
    }>(
      `/api/knowledge-bases/${encodeURIComponent(kbName)}/files?resource_library=true`,
      candidate.content_workspace_id
    )
    return (
      listed
        // Folders are organisational only — they hold no text to ground an
        // outline in, and their files are listed by full path anyway.
        .filter(entry => entry.type !== 'folder')
        .map(entry => ({
          key: JSON.stringify([candidate.content_workspace_id ?? '', 'file', kbName, entry.name]),
          kind: 'file' as const,
          sourceId: entry.name,
          label: entry.name,
          detail: tr('{{name}} 中的文件', 'File in {{name}}', { name: kbName }),
          available: true,
          kbName,
          path: entry.name,
          parentKey,
          content_workspace_id: candidate.content_workspace_id,
          content_workspace_name: candidate.content_workspace_name,
        }))
    )
  }
  if (candidate.kind === 'category') {
    const { items } = await listNotebookEntries({
      category_id: Number(candidate.sourceId),
      limit: MAX_CATEGORY_ENTRIES,
    })
    return items.map(entry => ({
      key: `question_bank:${entry.id}`,
      kind: 'question_bank' as const,
      sourceId: String(entry.id),
      label: entry.question.slice(0, 80) || tr('未命名题目', 'Untitled question'),
      detail: entry.is_correct
        ? tr('已答对', 'Answered correctly')
        : tr('答错过', 'Answered wrong'),
      available: true,
      excerpt: entry.question,
      parentKey,
    }))
  }
  if (candidate.kind === 'partner') {
    const sessions = await getPartnerSessions(candidate.sourceId)
    return sessions.map(session => ({
      key: `chat:partner:${candidate.sourceId}:${session.session_key}`,
      kind: 'chat' as const,
      // The reference form chat's own transcript reader understands.
      sourceId: `partner:${candidate.sourceId}:${session.session_key}`,
      label: session.title || tr('未命名对话', 'Untitled conversation'),
      detail: tr('{{count}} 条消息', '{{count}} messages', { count: session.message_count }),
      available: true,
      excerpt: session.last_message || '',
      parentKey,
    }))
  }
  if (candidate.kind === 'partner_group_root') {
    const sessions = await listPartnerGroupSessions(candidate.sourceId)
    return sessions.map(session => ({
      key: `partner_group:${candidate.sourceId}:${session.session_key}`,
      kind: 'partner_group' as const,
      sourceId: `${candidate.sourceId}:${session.session_key}`,
      label: session.title || tr('未命名讨论', 'Untitled discussion'),
      detail: tr('{{count}} 条消息', '{{count}} messages', { count: session.message_count }),
      available: true,
      parentKey,
    }))
  }
  return []
}

/**
 * Add or remove one source from the selection.
 *
 * The rule that needs stating: selecting a whole knowledge base drops the
 * individual documents picked out of it. Sending both means the same material
 * arrives twice — once as retrieval over the library, once as extracted file
 * text — and is counted twice when the outline's coverage is measured.
 *
 * Pure, and exported, so the wizard and its test cannot disagree about it.
 */
export function toggleSourceSelection(
  selected: Set<string>,
  key: string,
  candidates: readonly SourceCandidate[]
): Set<string> {
  const next = new Set(selected)
  if (next.has(key)) {
    next.delete(key)
    return next
  }
  next.add(key)
  for (const candidate of candidates) {
    if (candidate.parentKey === key) next.delete(candidate.key)
  }
  return next
}

/** Resolve a selected source to bounded prompt context; failures stay visible. */
export async function hydrateTopicSource(candidate: SourceCandidate): Promise<TopicSourceInput> {
  const source = await hydrateSource(candidate)
  return candidate.content_workspace_id === undefined
    ? source
    : {
        ...source,
        metadata: { ...source.metadata, content_workspace_id: candidate.content_workspace_id },
      }
}

async function hydrateSource(candidate: SourceCandidate): Promise<TopicSourceInput> {
  try {
    if (candidate.kind === 'book') {
      const { spine } = await sourceRequest<{
        spine: { chapters: { title: string; learning_objectives: string[]; summary: string }[] }
      }>(
        `/api/books/${encodeURIComponent(candidate.sourceId)}/spine`,
        candidate.content_workspace_id
      )
      return {
        kind: 'book',
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: spine.chapters
          .map(
            chapter =>
              `${chapter.title}: ${[...chapter.learning_objectives, chapter.summary]
                .filter(Boolean)
                .join('; ')}`
          )
          .join('\n')
          .slice(0, 8_000),
        available: true,
        metadata: { chapter_count: spine.chapters.length },
      }
    }
    if (candidate.kind === 'notebook') {
      const notebook = await sourceRequest<import('@/lib/notebook-api').NotebookDetail>(
        `/api/notebooks/${encodeURIComponent(candidate.sourceId)}`,
        candidate.content_workspace_id
      )
      return {
        kind: 'notebook',
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: notebook.records
          .slice(0, 16)
          .map(
            record =>
              `${record.title}\n${record.summary || record.user_query || ''}\n${record.output || ''}`
          )
          .join('\n\n')
          .slice(0, 8_000),
        available: true,
        metadata: { record_count: notebook.records.length },
      }
    }
    if (candidate.kind === 'file') {
      // No excerpt: the browser cannot read a PDF out of the knowledge base,
      // so the server extracts the text while grounding the outline (see
      // `_ground_file_source`). What travels from here is the address.
      return {
        kind: 'file',
        source_id: candidate.path || candidate.sourceId,
        label: candidate.label,
        excerpt: '',
        available: candidate.available,
        metadata: {
          kb_name: candidate.kbName || '',
          path: candidate.path || candidate.sourceId,
        },
      }
    }
    if (
      candidate.kind === 'chat' ||
      candidate.kind === 'question_bank' ||
      candidate.kind === 'cowriter' ||
      candidate.kind === 'partner_group'
    ) {
      // The listing already showed enough to ground an outline, and the full
      // text is read server-side during tutoring — so hydration here is an
      // address plus what the learner just looked at, not another fetch.
      return {
        kind: candidate.kind,
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: (candidate.excerpt || candidate.detail).slice(0, 4_000),
        available: candidate.available,
      }
    }
    return {
      kind: 'knowledge_base',
      source_id: candidate.sourceId,
      label: candidate.label,
      excerpt: candidate.detail,
      available: candidate.available,
    }
  } catch {
    return {
      // Containers never reach hydration (they are filtered out of
      // `candidates`), so the cast is narrowing a type, not a guess.
      kind: candidate.kind as TopicSourceKind,
      source_id: candidate.sourceId,
      label: candidate.label,
      excerpt: '',
      available: false,
      metadata: { unavailable_during_generation: true },
    }
  }
}

export async function sourceRequest<T>(path: string, workspaceId?: string): Promise<T> {
  const response = await apiFetch(apiUrl(scopedUrl(path, workspaceId)), { cache: 'no-store' })
  if (!response.ok) throw new Error(`Could not load source (${response.status})`)
  return response.json() as Promise<T>
}
