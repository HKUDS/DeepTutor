/**
 * Edit-branching tree helpers.
 *
 * The server stores all messages as a flat list per session, with
 * ``parent_message_id`` pointers — siblings share the same parent and
 * represent alternative continuations created by editing a user message.
 *
 * The UI shows a single linear path at a time. ``buildVisiblePath`` picks
 * that path from the flat list: starting at the root (parent = null), at
 * every branch point it follows ``selectedBranches[parent_id]`` if set,
 * otherwise it falls back to the child with the longest continuation. That
 * keeps an accidental short branch at an old node from hiding the rest of a
 * long conversation while still treating equally deep siblings as it did
 * before: the latest-created child wins, including an in-flight optimistic
 * message.
 */

import { isPersistedMessageId } from './optimistic-id'

/** SQLite rowid, optimistic client id, or opaque PocketBase record id. */
export type MessageId = number | string
export type BranchSelections = Record<string, MessageId>

export interface TranscriptVisibility {
  /** An unrendered saved row that connects its descendants to the tree. */
  hiddenFromTranscript?: boolean
}

export function isTranscriptMessage(message: TranscriptVisibility): boolean {
  return !message.hiddenFromTranscript
}

/** Find the last identified row in an already filtered transcript. */
export function tipMessageId<Id extends MessageId>(visible: { id?: Id }[]): Id | null {
  for (let index = visible.length - 1; index >= 0; index -= 1) {
    const id = visible[index].id
    if (id !== undefined) return id
  }
  return null
}

export interface BranchMessage extends TranscriptVisibility {
  id?: MessageId
  parentMessageId?: MessageId | null
}

const ROOT_KEY = 'null'

function parentKey(id: MessageId | null | undefined): string {
  return id == null ? ROOT_KEY : String(id)
}

// Large offset that pushes every optimistic (negative-id) sibling above
// every persisted (positive-id) sibling without overflowing safe-integer
// arithmetic. ``Date.now()`` lives around 1.7e12 today, so 1e15 leaves
// ample headroom and stays well under ``Number.MAX_SAFE_INTEGER``.
const OPTIMISTIC_RANK_OFFSET = 1e15

function siblingRank(message: BranchMessage): number {
  // PocketBase ids are opaque strings. The server already returns messages in
  // creation order, so a stable sort (all ranks equal) preserves it. Numeric
  // ids keep their natural order, and optimistic negative ids rank newest.
  const id = message.id
  if (typeof id === "string") return 0
  const numeric = id ?? 0
  return numeric < 0 ? OPTIMISTIC_RANK_OFFSET - numeric : numeric
}

/** Parent key the visible-path walk should start from.
 *
 *  Normally that is the session root. A session can also arrive with no root
 *  message at all — legacy rows whose parent was deleted before turn deletion
 *  re-parented descendants, or local state in the instant after DELETE_TURN.
 *  Those rows are still real history, so the walk starts from the dangling
 *  parent of the oldest orphan rather than rendering a blank page (#912).
 */
function walkStartKey<T extends BranchMessage>(
  allMessages: T[],
  childrenByParent: Map<string, T[]>
): string {
  if ((childrenByParent.get(ROOT_KEY)?.length ?? 0) > 0) return ROOT_KEY

  const known = new Set<MessageId>()
  for (const msg of allMessages) {
    if (msg.id !== undefined) known.add(msg.id)
  }
  const orphans = allMessages.filter(
    m => m.id !== undefined && m.parentMessageId != null && !known.has(m.parentMessageId)
  )
  // A pure cycle has no orphan entry point; fall back to the oldest message.
  const seeds = orphans.length > 0 ? orphans : allMessages.filter(m => m.id !== undefined)
  if (seeds.length === 0) return ROOT_KEY

  const oldest = seeds.reduce((a, b) => (siblingRank(b) < siblingRank(a) ? b : a))
  return parentKey(oldest.parentMessageId)
}

export interface SiblingInfo {
  /** Number of alternative branches at this point, including this one. */
  total: number
  /** 1-based index of the current branch in chronological order. */
  index: number
  /** All sibling message ids in chronological (creation) order. */
  siblingIds: MessageId[]
  /** Parent message id (``null`` if at the session root). */
  parentId: MessageId | null
}

export interface BranchPoint extends SiblingInfo {
  /** Position of the fork in the visible transcript, even if its child is hidden. */
  visibleIndex: number
}

export interface VisiblePathResult<T extends BranchMessage> {
  /** The flat message list to render, in chronological order. */
  messages: T[]
  /** Forks on the selected path, in walk order, with their original ids. */
  branchPoints: BranchPoint[]
  /** The last node on the selected path, including any unrendered node. */
  tipId: MessageId | null
}

function downstreamDepth<T extends BranchMessage>(
  parentKey: string,
  childrenByParent: Map<string, T[]>,
  depthByParent: Map<string, number>,
  activeParents: Set<string>
): number {
  const cached = depthByParent.get(parentKey)
  if (cached !== undefined) return cached
  if (activeParents.has(parentKey)) return 0

  // A long transcript must not consume the JavaScript call stack. Compute
  // depths in postorder while retaining the same cycle guard and memoization.
  const frame = (key: string) => ({ key, children: childrenByParent.get(key) ?? [], index: 0, depth: 0 })
  const stack = [frame(parentKey)]
  activeParents.add(parentKey)
  while (stack.length) {
    const current = stack[stack.length - 1]
    const child = current.children[current.index++]
    if (!child) {
      stack.pop()
      activeParents.delete(current.key)
      depthByParent.set(current.key, current.depth)
      if (!stack.length) return current.depth
      const parent = stack[stack.length - 1]
      parent.depth = Math.max(parent.depth, 1 + current.depth)
      continue
    }
    if (child.id === undefined) {
      current.depth = Math.max(current.depth, 1)
      continue
    }
    const key = String(child.id)
    const depth = depthByParent.get(key)
    if (depth !== undefined || activeParents.has(key)) {
      current.depth = Math.max(current.depth, 1 + (depth ?? 0))
    } else {
      activeParents.add(key)
      stack.push(frame(key))
    }
  }
  return 0
}

export function buildVisiblePath<T extends BranchMessage>(
  allMessages: T[],
  selectedBranches: BranchSelections | undefined
): VisiblePathResult<T> {
  // Group by parent.
  const childrenByParent = new Map<string, T[]>()
  for (const msg of allMessages) {
    if (msg.id === undefined) continue
    const key = parentKey(msg.parentMessageId)
    const arr = childrenByParent.get(key)
    if (arr) arr.push(msg)
    else childrenByParent.set(key, [msg])
  }
  for (const arr of childrenByParent.values()) {
    arr.sort((a, b) => siblingRank(a) - siblingRank(b))
  }

  const selection = selectedBranches ?? {}
  const visible: T[] = []
  const branchPoints: BranchPoint[] = []
  const depthByParent = new Map<string, number>()
  const guard = new Set<string>()
  let currentParent = walkStartKey(allMessages, childrenByParent)
  let tipId: MessageId | null = null
  // Bound the walk defensively against pathological data (loops).
  let safety = 10_000
  while (safety > 0) {
    safety -= 1
    if (guard.has(currentParent)) break
    guard.add(currentParent)
    const children = childrenByParent.get(currentParent)
    if (!children || children.length === 0) break

    let chosen: T
    if (children.length === 1) {
      chosen = children[0]
    } else {
      const selectedId = selection[currentParent]
      // String comparison keeps SQLite numeric ids and PocketBase string ids
      // addressing the same child.
      const selected = selectedId !== undefined
        ? children.find(c => c.id !== undefined && String(c.id) === String(selectedId))
        : undefined
      if (selected) {
        chosen = selected
      } else {
        chosen = children[0]
        let chosenDepth = -1
        for (const child of children) {
          const depth =
            child.id === undefined
              ? 1
              : 1 + downstreamDepth(String(child.id), childrenByParent, depthByParent, new Set())
          if (depth >= chosenDepth) {
            chosen = child
            chosenDepth = depth
          }
        }
      }
    }
    if (children.length > 1 && chosen.id !== undefined) {
      const idx = children.findIndex(c => c.id === chosen.id)
      branchPoints.push({
        visibleIndex: visible.length,
        total: children.length,
        index: idx + 1,
        siblingIds: children.map(c => c.id!).filter(id => id !== undefined),
        parentId: chosen.parentMessageId ?? null,
      })
    }

    if (isTranscriptMessage(chosen)) visible.push(chosen)
    if (chosen.id === undefined) break
    tipId = chosen.id
    currentParent = String(chosen.id)
  }

  return { messages: visible, branchPoints, tipId }
}

/** Select the ancestors of a persisted message without mutating saved preferences. */
export function selectMessageBranch<T extends BranchMessage>(
  messages: T[],
  selectedBranches: BranchSelections | undefined,
  targetId: string,
): BranchSelections | null {
  const byId = new Map<string, T>()
  for (const message of messages) {
    if (isPersistedMessageId(message.id)) byId.set(String(message.id), message)
  }
  let message = byId.get(targetId)
  if (!message) return null
  const selection = { ...selectedBranches }
  const visited = new Set<string>()
  while (message && message.id !== undefined) {
    const id = String(message.id)
    if (visited.has(id)) return null
    visited.add(id)
    selection[parentKey(message.parentMessageId)] = message.id
    message = message.parentMessageId == null ? undefined : byId.get(String(message.parentMessageId))
  }
  return buildVisiblePath(messages, selection).messages.some(row =>
    row.id !== undefined && String(row.id) === targetId
  ) ? selection : null
}

/** The conversation on screen, for downloading it. The flat list also
 *  holds edited-away branches. Rows without any parent ids (legacy sessions)
 *  form no tree to choose from, so all of them are kept, as resend does. */
export function onScreenMessages<T extends BranchMessage>(
  messages: T[],
  selectedBranches: BranchSelections | undefined,
): T[] {
  return messages.every(message => message.parentMessageId == null)
    ? messages
    : buildVisiblePath(messages, selectedBranches).messages
}

/** Match the server's deletion receipt. Parent links, not ID order or row
 *  adjacency, identify the nearest surviving ancestor of a removed turn. */
export function spliceRemovedRows<
  T extends BranchMessage
>(messages: T[], removedIds: Iterable<MessageId>): T[] {
  const removed = new Set(removedIds)
  if (!removed.size) return messages

  const parents = new Map<MessageId, MessageId | null>()
  for (const msg of messages) {
    if (msg.id != null && removed.has(msg.id)) {
      parents.set(msg.id, msg.parentMessageId ?? null)
    }
  }
  if (!parents.size) return messages

  return messages
    .filter(msg => msg.id == null || !removed.has(msg.id))
    .map(msg => {
      let parent = msg.parentMessageId
      if (parent == null || !parents.has(parent)) return msg
      // A malformed cycle among deleted rows must not block rendering.
      for (let hops = 0; parent != null && parents.has(parent); hops++) {
        parent = hops >= parents.size ? null : parents.get(parent) ?? null
      }
      return { ...msg, parentMessageId: parent }
    })
}

/** Normalize untrusted branch maps using the same checks as outgoing writes. */
export function normalizeBranchSelections(value: unknown): BranchSelections {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const result: BranchSelections = {}
  for (const [key, id] of Object.entries(value)) {
    if (isPersistedMessageId(id)) result[key] = id
  }
  return result
}

/** Only persist real server ids. Optimistic ids are local to this tab. */
export function persistedBranchSelections(selections: BranchSelections): BranchSelections {
  return normalizeBranchSelections(selections)
}

/** Select a freshly-created child at a branch point.
 *
 * Sending a message can create a sibling even when the parent previously had
 * only one visible child (notably message edits). Persisting that choice with
 * the optimistic id also lets reconcileTurnIds remap it to the server id.
 */
export function selectChildBranch(
  selectedBranches: BranchSelections,
  parentId: MessageId | null,
  childId: MessageId
): BranchSelections {
  return {
    ...selectedBranches,
    [parentKey(parentId)]: childId,
  }
}

/**
 * Find the most recent child id under ``parentId`` from a flat message
 * list. Used after an edit to auto-select the freshly persisted sibling.
 * Persisted rows only — optimistic in-flight rows aren't
 * useful as a persisted selection target.
 */
export function latestChildId(
  allMessages: BranchMessage[],
  parentId: MessageId | null
): MessageId | null {
  const key = parentKey(parentId)
  let best: MessageId | null = null
  for (const m of allMessages) {
    if (parentKey(m.parentMessageId) !== key || !isPersistedMessageId(m.id)) continue
    // Opaque records arrive in creation order. Only SQLite ids are sortable.
    if (typeof m.id === 'string' || typeof best !== 'number' || m.id > best) best = m.id
  }
  return best
}


export function pruneHiddenLeaves<T extends BranchMessage & { role: string }>(rows: T[]): T[] {
  // An interrupted reply can be empty and still link later questions to
  // the root. Keep such ancestors for branch traversal, while dropping
  // hidden rows that cannot lead to any content so empty sessions stay empty.
  const hiddenById = new Map<string, T>();
  for (const row of rows) {
    if (!isTranscriptMessage(row) && row.id != null) {
      hiddenById.set(String(row.id), row);
    }
  }
  const ancestors = new Set<T>();
  for (const row of rows) {
    if (!isTranscriptMessage(row)) continue;
    let parent = row.parentMessageId;
    while (parent != null) {
      const hidden = hiddenById.get(String(parent));
      if (!hidden || ancestors.has(hidden)) break;
      ancestors.add(hidden);
      parent = hidden.parentMessageId;
    }
  }
  const prunedReplyParents = new Set<string>();
  const retained = rows.filter((row) => {
    if (isTranscriptMessage(row) || ancestors.has(row)) return true;
    if (row.role === "assistant" && row.parentMessageId != null) {
      prunedReplyParents.add(String(row.parentMessageId));
    }
    return false;
  });
  // The delete endpoint still sees pruned replies when it pairs a user row
  // with its first direct assistant child.
  return retained.map((row) =>
    row.role === "user" && row.id != null && prunedReplyParents.has(String(row.id))
      ? { ...row, hasPrunedAssistantReply: true }
      : row,
  );
}
