import type { useRouter } from 'next/navigation'
import { notifyCoWriterChanged } from '@/lib/co-writer-events'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import { deleteCoWriterDocument } from '@/lib/co-writer-api'
import { createNote, getNote, listNotes, saveNote, type NotePage, type NoteSummary } from '@/lib/notes-api'

import { noteDraftKey, prepareNoteDestination, restoreNoteDraft, type NoteTreeView } from './useNoteNavigation'

type Target = NotePage | NoteSummary

export type PageAction = { open: string } | { create: string | null } | { remove: Target } | { pin: NoteSummary } | { archive: Target }

async function loadExistingPage(id: string, owner: string | null) {
  const [doc, { default: Editor }] = await Promise.all([getNote(id), import('./NoteEditor')])
  return owner
    ? { ...restoreNoteDraft(doc, noteDraftKey(owner, id)), owner, Editor }
    : { doc, Editor }
}

export async function applyPageAction(action: PageAction, {
  current, pages, treeOpen, treeView, workspace, owner, router, isMounted, updateChild, updatePinned, onPageRemoved, refreshPages,
}: {
  current: NotePage
  pages: NoteSummary[]
  treeOpen: boolean
  treeView: NoteTreeView
  workspace: string
  owner: string | null
  router: Pick<ReturnType<typeof useRouter>, 'push' | 'replace'>
  isMounted: () => boolean
  updateChild: (page: NotePage, bodyChanged: boolean) => void
  updatePinned: (page: NotePage) => void
  onPageRemoved?: (id: string) => void
  refreshPages: () => Promise<void> | void
}) {
  const active = () => isMounted() && activeWorkspaceId() === workspace
  if (!active()) return false
  let destination: Parameters<typeof prepareNoteDestination>[0]
  if ('pin' in action) {
    const target = action.pin.id === current.id ? current : action.pin
    const updated = await saveNote(target.id, { pinned: !target.pinned, expected_revision: target.revision })
    if (active()) {
      if (target.id === current.id) updateChild(updated, false)
      updatePinned(updated)
    }
    notifyCoWriterChanged()
    return false
  }
  if ('archive' in action) {
    const target = action.archive.id === current.id ? current : action.archive
    const updated = await saveNote(target.id, {
      archived: !target.archived,
      expected_revision: target.revision,
    })
    notifyCoWriterChanged()
    if (!active()) return false
    // Archiving the open page (or an ancestor of it) folds it out of the
    // tree, so land on the nearest page that stays visible, like delete.
    const byId = new Map(pages.map(page => [page.id, page]))
    let foldsCurrent = updated.archived && target.id === current.id
    for (let cursor = current.parent_id; cursor && !foldsCurrent; ) {
      if (cursor === target.id) foldsCurrent = updated.archived
      cursor = byId.get(cursor)?.parent_id ?? null
    }
    if (!foldsCurrent) {
      if (target.id === current.id) updateChild(updated, false)
      await refreshPages()
      return false
    }
    if (onPageRemoved) {
      onPageRemoved(target.id)
      return false
    }
    destination = await loadDestination(target, pages, treeOpen, workspace, owner)
    if (!active()) return false
    prepareNoteDestination({ ...destination, treeView })
    const url = scopedUrl(destination.doc ? `/co-writer/${destination.doc.id}` : '/co-writer', workspace)
    router.replace(url, { scroll: false })
    return true
  }
  if ('open' in action) {
    destination = { ...await loadExistingPage(action.open, owner), pages, treeOpen, workspace }
  } else if ('create' in action) {
    const [doc, { default: Editor }] = await Promise.all([createNote('', action.create), import('./NoteEditor')])
    if (action.create) treeView.collapsed.delete(action.create)
    destination = { doc, Editor, pages: [{ ...doc, preview: '' }, ...pages], treeOpen, workspace }
  } else {
    const target = action.remove
    await deleteCoWriterDocument(target.id)
    notifyCoWriterChanged()
    if (!active()) return false
    if (target.id !== current.id) {
      // Another client may already have moved or edited this child.
      if (current.parent_id === target.id) {
        const child = await getNote(current.id)
        if (!active()) return false
        const bodyChanged = child.content !== current.content ||
          JSON.stringify(child.blocks) !== JSON.stringify(current.blocks)
        updateChild(child, bodyChanged)
      }
      await refreshPages()
      return false
    }
    if (onPageRemoved) {
      onPageRemoved(target.id)
      return false
    }
    destination = await loadDestination(target, pages, treeOpen, workspace, owner)
  }
  if (!active()) return false
  prepareNoteDestination({ ...destination, treeView })
  const url = scopedUrl(destination.doc ? `/co-writer/${destination.doc.id}` : '/co-writer', workspace)
  if ('remove' in action) router.replace(url, { scroll: false })
  else router.push(url, { scroll: false })
  return true
}

async function loadDestination(
  target: Target,
  pages: NoteSummary[],
  treeOpen: boolean,
  workspace: string,
  owner: string | null
) {
  const [listed, parent] = await Promise.all([
    listNotes().then(r => r.documents).catch(() => null),
    target.parent_id ? loadExistingPage(target.parent_id, owner).catch(() => null) : null,
  ])
  // Never hand off client-guessed promoted children with stale pre-delete revisions.
  const remaining = listed ?? pages.filter(p => p.id !== target.id && p.parent_id !== target.id)
  return { ...parent, doc: parent?.doc, pages: remaining, workspace, treeOpen }
}
