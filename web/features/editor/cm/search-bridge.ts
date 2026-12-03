import {
  SearchQuery,
  findNext,
  findPrevious,
  getSearchQuery,
  replaceAll,
  replaceNext,
  search,
  setSearchQuery,
} from '@codemirror/search'
import type { EditorView } from '@codemirror/view'

export interface SearchStats {
  currentMatchIndex: number
  totalMatches: number
  regexError: string | null
}

export function searchExtension() {
  return search({
    createPanel: () => {
      // We render our own localized SearchBar UI in React, backed by @codemirror/search state.
      const dummy = document.createElement('div')
      dummy.style.display = 'none'
      return { dom: dummy }
    },
  })
}

export function validateRegexpQuery(query: string, isRegexp: boolean): string | null {
  if (!isRegexp || !query) return null
  try {
    new RegExp(query)
    return null
  } catch (error) {
    return error instanceof Error ? error.message : 'Invalid regular expression'
  }
}

export function applySearchQuery(
  view: EditorView,
  opts: {
    search: string
    replace: string
    caseSensitive: boolean
    wholeWord: boolean
    regexp: boolean
  }
): SearchStats {
  const err = validateRegexpQuery(opts.search, opts.regexp)
  if (err || !opts.search) {
    view.dispatch({
      effects: setSearchQuery.of(
        new SearchQuery({
          search: '',
          replace: opts.replace,
          caseSensitive: opts.caseSensitive,
          wholeWord: opts.wholeWord,
          regexp: opts.regexp,
        })
      ),
    })
    return { currentMatchIndex: -1, totalMatches: 0, regexError: err }
  }

  const query = new SearchQuery({
    search: opts.search,
    replace: opts.replace,
    caseSensitive: opts.caseSensitive,
    wholeWord: opts.wholeWord,
    regexp: opts.regexp,
  })
  view.dispatch({ effects: setSearchQuery.of(query) })
  return measureSearchStats(view, query)
}

export function measureSearchStats(
  view: EditorView,
  explicitQuery?: SearchQuery
): SearchStats {
  const query = explicitQuery ?? getSearchQuery(view.state)
  if (!query.search || !query.valid) {
    return {
      currentMatchIndex: -1,
      totalMatches: 0,
      regexError: query.search && !query.valid ? 'Invalid regular expression' : null,
    }
  }

  const cursor = query.getCursor(view.state.doc)
  const sel = view.state.selection.main
  let total = 0
  let current = -1

  for (let next = cursor.next(); !next.done; next = cursor.next()) {
    if (next.value.from === sel.from && next.value.to === sel.to) {
      current = total
    } else if (current === -1 && next.value.from >= sel.from) {
      current = total
    }
    total += 1
    if (total > 10_000) break
  }

  if (total > 0 && current === -1) {
    current = 0
  }

  return {
    currentMatchIndex: current,
    totalMatches: total,
    regexError: null,
  }
}

export function runFindNext(view: EditorView): SearchStats {
  findNext(view)
  return measureSearchStats(view)
}

export function runFindPrevious(view: EditorView): SearchStats {
  findPrevious(view)
  return measureSearchStats(view)
}

export function runReplaceNext(view: EditorView): SearchStats {
  if (!view.state.readOnly) {
    replaceNext(view)
  }
  return measureSearchStats(view)
}

export function runReplaceAll(view: EditorView): SearchStats {
  if (!view.state.readOnly) {
    replaceAll(view)
  }
  return measureSearchStats(view)
}
