'use client'

import { useSyncExternalStore } from 'react'
import { openSharedEventStream } from './shared-event-stream'
import { activeWorkspaceId } from './workspace-scope'
import {
  getTaskBoard,
  normalizeTaskBoard,
  subscribeTaskBoardChanges,
  taskBoardUrl,
  type TaskBoard,
} from './task-board-api'

interface State {
  board: TaskBoard | null
  error: boolean
}
const empty: State = { board: null, error: false }
let state = empty
const listeners = new Set<() => void>()
let generation = 0
let refreshing: Promise<void> | undefined
let owners = 0
let stop: (() => void) | undefined
let syncWorkspaceId: string | undefined
/** The newest account revision another tab's stream reported. */
let reportedRevision = -1

function accept(board: TaskBoard) {
  // A delayed GET or mutation must not roll back a newer streamed snapshot.
  if (state.board && board.revision < state.board.revision) return
  state = { board: normalizeTaskBoard(board), error: false }
  listeners.forEach(listener => listener())
}
export async function refreshTaskBoard() {
  if (refreshing) return refreshing
  const currentGeneration = generation
  const requestedRevision = reportedRevision
  refreshing = (async () => {
    try {
      const board = await getTaskBoard(undefined, syncWorkspaceId ?? activeWorkspaceId())
      if (generation === currentGeneration) accept(board)
    } catch {
      if (generation === currentGeneration) {
        state = { ...state, error: true }
        listeners.forEach(listener => listener())
      }
    } finally {
      if (generation === currentGeneration) {
        refreshing = undefined
        // A report that arrived meanwhile may be newer than this response.
        if (reportedRevision > requestedRevision) noteTaskBoardRevision(reportedRevision)
      }
    }
  })()
  return refreshing
}

/** The revision is the account's; the board itself is always read for this workspace. */
function noteTaskBoardRevision(revision: number) {
  reportedRevision = Math.max(reportedRevision, revision)
  if (!state.board || state.board.revision < reportedRevision) void refreshTaskBoard()
}

/** One subscription per workspace board, owned by the workspace shell and reset with its scope. */
export function startTaskBoardSync({ stream = true }: { stream?: boolean } = {}) {
  if (++owners === 1) {
    const workspaceId = activeWorkspaceId()
    syncWorkspaceId = workspaceId
    const currentGeneration = generation
    const isCurrent = () => generation === currentGeneration
    const unsubscribe = subscribeTaskBoardChanges((board, responseWorkspaceId) => {
      if (isCurrent() && responseWorkspaceId === workspaceId) accept(board)
    })
    void refreshTaskBoard()
    let fallback: ReturnType<typeof setInterval> | undefined
    const setFallback = (active: boolean) => {
      clearInterval(fallback)
      fallback = active
        ? setInterval(() => {
            if (!document.hidden) void refreshTaskBoard()
          }, 3000)
        : undefined
    }
    if (stream) setFallback(true)
    const closeStream = stream
      ? openSharedEventStream({
          name: 'task-board',
          url: () => taskBoardUrl('/events', workspaceId),
          onData: data => {
            if (!isCurrent()) return
            try {
              accept(JSON.parse(data))
            } catch {
              void refreshTaskBoard()
            }
          },
          onRevision: noteTaskBoardRevision,
          onLive: live => setFallback(!live),
        })
      : undefined
    const focus = () => {
      if (!document.hidden) void refreshTaskBoard()
    }
    window.addEventListener('focus', focus)
    document.addEventListener('visibilitychange', focus)
    stop = () => {
      unsubscribe()
      closeStream?.()
      clearInterval(fallback)
      window.removeEventListener('focus', focus)
      document.removeEventListener('visibilitychange', focus)
    }
  }
  return () => {
    if (--owners === 0) {
      stop?.()
      stop = undefined
      state = empty
      syncWorkspaceId = undefined
      reportedRevision = -1
      generation++
      refreshing = undefined
    }
  }
}
function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
export function useTaskBoard() {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => empty
  )
}
