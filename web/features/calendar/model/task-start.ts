import { getTaskBoard, updateTaskCard } from '@/lib/task-board-api'
import { browserStorage } from '@/shared/storage'
import type { Occurrence } from '../transport/api'

const STARTED_KEY = 'deeptutor.calendar.task-starts'

/**
 * Whether an instance's card should move now: opted in, timed, linked, and
 * under way. Instances that already ended are left alone, so opening
 * DeepTutor days later never reshuffles old cards.
 */
export function startsTaskNow(occurrence: Occurrence, now: number): boolean {
  return (
    occurrence.task_autostart &&
    !occurrence.all_day &&
    Boolean(occurrence.task_id) &&
    occurrence.task_workspace_id !== null &&
    new Date(occurrence.start).getTime() <= now &&
    now < new Date(occurrence.end).getTime()
  )
}

/**
 * Move the linked card from To do to In progress, at most once per instance
 * across tabs: a card already started, finished, archived, or moved back to
 * To do after this ran stays where it is.
 */
export async function startLinkedTask(occurrence: Occurrence, now: number, signal: AbortSignal) {
  const id = JSON.stringify([occurrence.task_workspace_id, occurrence.task_id, occurrence.id, occurrence.start])
  const run = async () => {
    if (signal.aborted || !startsTaskNow(occurrence, now)) return
    let started: Record<string, number> = {}
    try {
      started = JSON.parse(browserStorage.readRaw('local', STARTED_KEY) ?? '{}')
    } catch {}
    if (!started || typeof started !== 'object' || Array.isArray(started)) started = {}
    if (started[id]) return
    // The card's own workspace, which need not be the one this tab shows.
    const workspaceId = occurrence.task_workspace_id ?? ''
    const board = await getTaskBoard(signal, workspaceId)
    if (signal.aborted) return
    const card = board.cards.find(item => item.id === occurrence.task_id)
    if (card && !card.archived && card.status === 'todo')
      await updateTaskCard(card.id, { status: 'doing' }, workspaceId)
    // Entries are kept until their instance ends; it can never fire after that.
    started = Object.fromEntries(Object.entries(started).filter(([, end]) => end > now))
    started[id] = new Date(occurrence.end).getTime()
    try {
      browserStorage.writeRaw('local', STARTED_KEY, JSON.stringify(started))
    } catch {}
  }
  if (navigator.locks) await navigator.locks.request('deeptutor-calendar-task-start', run)
  else await run()
}
