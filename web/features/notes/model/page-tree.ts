import type { NoteSummary } from '@/lib/notes-api'

/** Pages shown in the default tree and library: everything not archived. */
export function visiblePages(pages: NoteSummary[]): NoteSummary[] {
  return pages.filter(page => !page.archived)
}

/** Archived pages whose parent is not archived: the roots of archived
 *  subtrees, which is what an "Archived" list shows and restores. */
export function archivedRoots(pages: NoteSummary[]): NoteSummary[] {
  const byId = new Map(pages.map(page => [page.id, page]))
  return pages.filter(
    page => page.archived && !(page.parent_id && byId.get(page.parent_id)?.archived)
  )
}

export function pageDescendants(pages: NoteSummary[], id: string): Set<string> {
  const result = new Set([id])
  const queue = [id]
  for (let i = 0; i < queue.length; i++) {
    for (const page of pages) {
      if (page.parent_id === queue[i] && !result.has(page.id)) {
        result.add(page.id)
        queue.push(page.id)
      }
    }
  }
  return result
}
