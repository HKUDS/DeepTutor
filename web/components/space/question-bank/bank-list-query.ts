import type { AssessmentSource, ScoreTrend } from '@/lib/notebook-api'

/**
 * What the learner is currently looking at.
 *
 * A discriminated union rather than two independent pieces of state: a
 * filter and a category are two views of the same axis, and holding them
 * separately makes "wrong answers, but also inside category 3, but also
 * uncategorized" representable when it is not a real thing.
 */
export type BankScope =
  | { kind: 'all' | 'wrong' | 'unresolved' | 'bookmarked' | 'uncategorized' }
  | { kind: 'category'; categoryId: number }

export type BankSort = 'recent' | 'oldest'

export interface ReviewFilters {
  source: AssessmentSource | ''
  materialId: string
  scoreTrend: ScoreTrend | ''
}

/**
 * What the question list is showing, as its address says it.
 *
 * Kept in the URL rather than in storage: Back, refresh and the way out of the
 * editor all return to the same list, and a workspace switch — which opens the
 * bare page — cannot carry one workspace's tags or materials into another.
 */
export interface BankListState {
  scope: BankScope
  filters: ReviewFilters
  search: string
  sort: BankSort
  /** Zero-based; the address counts from one. */
  page: number
}

const KEYS = ['show', 'tag', 'q', 'source', 'material', 'trend', 'sort', 'page']
const SCOPES = ['wrong', 'unresolved', 'bookmarked', 'uncategorized'] as const
const SOURCES: readonly AssessmentSource[] = [
  'deep_question',
  'mastery_path',
  'immersive_reading',
  'book',
  'partner_chat',
  'import',
  'manual',
]
const TRENDS: readonly ScoreTrend[] = ['new', 'improved', 'declined', 'unchanged']

const positive = (value: string | null) =>
  value && /^[1-9]\d{0,14}$/.test(value) ? Number(value) : null

/** Anything the address gets wrong falls back to the unfiltered list. */
export function readBankList(params: URLSearchParams): BankListState {
  const tag = positive(params.get('tag'))
  const show = SCOPES.find(kind => kind === params.get('show'))
  return {
    scope: tag ? { kind: 'category', categoryId: tag } : { kind: show ?? 'all' },
    filters: {
      source: SOURCES.find(source => source === params.get('source')) ?? '',
      materialId: params.get('material') ?? '',
      scoreTrend: TRENDS.find(trend => trend === params.get('trend')) ?? '',
    },
    search: params.get('q') ?? '',
    sort: params.get('sort') === 'oldest' ? 'oldest' : 'recent',
    page: (positive(params.get('page')) ?? 1) - 1,
  }
}

/** `params` with the list's part of it dropped. */
export function withoutBankList(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params)
  KEYS.forEach(key => next.delete(key))
  return next
}

/** `params` with the list's part of it replaced; defaults are left out. */
export function writeBankList(params: URLSearchParams, state: BankListState): URLSearchParams {
  const next = withoutBankList(params)
  const { scope, filters } = state
  if (scope.kind === 'category') next.set('tag', String(scope.categoryId))
  else if (scope.kind !== 'all') next.set('show', scope.kind)
  if (state.search.trim()) next.set('q', state.search.trim())
  if (filters.source) next.set('source', filters.source)
  if (filters.materialId) next.set('material', filters.materialId)
  if (filters.scoreTrend) next.set('trend', filters.scoreTrend)
  if (state.sort !== 'recent') next.set('sort', state.sort)
  if (state.page > 0) next.set('page', String(state.page + 1))
  return next
}

/** Only the part that brings the learner back to the same list. */
export function bankReturnQuery(params: URLSearchParams): URLSearchParams {
  const next = writeBankList(new URLSearchParams(), readBankList(params))
  if (params.get('view') === 'mistakes') next.set('view', 'mistakes')
  return next
}
