import test from 'node:test'
import assert from 'node:assert/strict'
import {
  buildVisiblePath,
  pruneHiddenLeaves,
  spliceRemovedRows,
  latestChildId,
  normalizeBranchSelections,
  tipMessageId,
  persistedBranchSelections,
} from '../lib/message-branches'

type TreeMessage = {
  id: number
  role: 'user' | 'assistant'
  content: string
  parentMessageId: number | null
}

function conversationWithShortBranch() {
  const messages: TreeMessage[] = [
    { id: 1, role: 'user', content: 'question 1', parentMessageId: null },
  ]
  for (let round = 1; round <= 310; round++) {
    const previousId = messages[messages.length - 1].id!
    messages.push({
      id: round * 2,
      role: 'assistant' as const,
      content: `answer ${round}`,
      parentMessageId: previousId,
    })
    if (round === 310) break
    messages.push({
      id: round * 2 + 1,
      role: 'user' as const,
      content: `question ${round + 1}`,
      parentMessageId: round * 2,
    })
  }
  messages.push({
    id: 9000,
    role: 'user' as const,
    content: 'accidental branch',
    parentMessageId: 249,
  })
  return messages
}

test('an unselected short branch does not hide the longest continuation', () => {
  const messages = conversationWithShortBranch()
  const visible = buildVisiblePath(messages, {})

  assert.equal(visible.messages.length, 620)
  assert.equal(visible.messages.at(-1)?.id, 620)
  assert.equal(
    visible.messages.some(message => message.id === 9000),
    false
  )
  assert.deepEqual(visible.branchPoints, [
    { visibleIndex: 249, total: 2, index: 1, siblingIds: [250, 9000], parentId: 249 },
  ])
})

test('an explicit branch selection still overrides the deepest path', () => {
  const messages = conversationWithShortBranch()
  const visible = buildVisiblePath(messages, { '249': 9000 })

  assert.equal(visible.messages.length, 250)
  assert.equal(visible.messages.at(-1)?.content, 'accidental branch')
  assert.deepEqual(visible.branchPoints, [
    { visibleIndex: 249, total: 2, index: 2, siblingIds: [250, 9000], parentId: 249 },
  ])
})


test('deleting a middle turn keeps every later turn on the visible path', () => {
  const messages: TreeMessage[] = []
  let parent: number | null = null
  for (let turn = 0; turn < 6; turn++) {
    const userId = turn * 2 + 1
    const assistantId = userId + 1
    messages.push({ id: userId, role: 'user', content: `q${turn}`, parentMessageId: parent })
    messages.push({ id: assistantId, role: 'assistant', content: `a${turn}`, parentMessageId: userId })
    parent = assistantId
  }

  // The UI deletes the third turn's user row (id 5); its assistant row (6)
  // goes with it. The next turn (7) must ride up to the previous assistant,
  // exactly like the server's parent-pointer splice.
  const next = spliceRemovedRows(messages, [5, 6])
  const visible = buildVisiblePath(next, {})

  assert.equal(visible.messages.length, messages.length - 2)
  assert.deepEqual(
    visible.messages.map(message => message.content),
    ['q0', 'a0', 'q1', 'a1', 'q3', 'a3', 'q4', 'a4', 'q5', 'a5'],
  )
})

test("long continuations remain visible without overflowing the call stack", () => {
  const chain = Array.from({ length: 5000 }, (_, i) => ({ id: i + 1, parentMessageId: i === 0 ? null : i }))
  const newerShortBranch = { id: 6000, parentMessageId: null }
  const result = buildVisiblePath([...chain, newerShortBranch], undefined)
  assert.equal(result.messages.length, 5000)
  assert.equal(result.messages[0].id, 1)
  assert.equal(result.messages.at(-1)?.id, 5000)
  assert.deepEqual(buildVisiblePath([...chain, newerShortBranch], { null: 6000 }).messages, [newerShortBranch])
})

test('deleting non-adjacent opaque ids reconnects descendants by parent pointers', () => {
  const rows = [
    { id: 'root', parentMessageId: null },
    { id: 'question', parentMessageId: 'root' },
    { id: 'other', parentMessageId: 'root' },
    { id: 'answer', parentMessageId: 'question' },
    { id: 'follow-up', parentMessageId: 'answer' },
  ]
  assert.deepEqual(spliceRemovedRows(rows, ['question', 'answer']), [
    rows[0], rows[2], { ...rows[4], parentMessageId: 'root' },
  ])
})

test("PocketBase string ids keep an explicit branch selection", () => {
  const messages = [
    { id: 'root', role: 'user', content: 'root', parentMessageId: null },
    { id: 'left', role: 'assistant', content: 'left', parentMessageId: 'root' },
    { id: 'right', role: 'assistant', content: 'right', parentMessageId: 'root' },
    { id: 'tail', role: 'user', content: 'tail', parentMessageId: 'right' },
  ]

  const visible = buildVisiblePath(messages, { root: 'right' })
  assert.equal(latestChildId(messages, 'root'), 'right')
  assert.equal(latestChildId(messages.slice().reverse(), 'root'), 'left')
  assert.equal(visible.tipId, 'tail')
  assert.equal(tipMessageId(visible.messages), 'tail')
  assert.deepEqual(visible.branchPoints[0]?.siblingIds, ['left', 'right'])
  assert.deepEqual(
    visible.messages.map(message => message.content),
    ['root', 'right', 'tail'],
  )
})

test("consecutive hidden forks keep both selections at the next visible message", () => {
  const rows = [
    { id: 1, parentMessageId: null },
    { id: 2, parentMessageId: 1 },
    { id: 3, parentMessageId: 1, hiddenFromTranscript: true },
    { id: 4, parentMessageId: 3 },
    { id: 5, parentMessageId: 3, hiddenFromTranscript: true },
    { id: 6, parentMessageId: 5 },
  ]
  const selected = buildVisiblePath(rows, { 1: 3, 3: 5 })
  assert.deepEqual(selected.messages.map(({ id }) => id), [1, 6])
  assert.equal(selected.tipId, 6)
  assert.deepEqual(selected.branchPoints, [
    { visibleIndex: 1, total: 2, index: 2, siblingIds: [2, 3], parentId: 1 },
    { visibleIndex: 1, total: 2, index: 2, siblingIds: [4, 5], parentId: 3 },
  ])
})

test("branch selection normalization keeps PocketBase ids and drops optimistic rows", () => {
  assert.deepEqual(
    normalizeBranchSelections({
      null: 'right',
      root: 'left',
      optimistic: -4,
      zero: 0,
      empty: '',
    }),
    { null: 'right', root: 'left' },
  )
  assert.deepEqual(
    persistedBranchSelections({
      null: 'right',
      optimistic: -4,
      zero: 0,
    }),
    { null: 'right' },
  )
})


test('deleting the last visible descendants restores the same parent as reloading', () => {
  const rows = [
    { id: 1, role: 'user', content: 'Q1', parentMessageId: null },
    { id: 2, role: 'assistant', content: 'A1', parentMessageId: 1 },
    { id: 3, role: 'assistant', content: '', parentMessageId: 1, hiddenFromTranscript: true },
    { id: 4, role: 'user', content: 'Q2', parentMessageId: 3 },
    { id: 5, role: 'assistant', content: 'A2', parentMessageId: 4 },
  ]
  const remaining = pruneHiddenLeaves(spliceRemovedRows(rows, [4, 5]))
  assert.deepEqual(remaining.map(row => row.id), [1, 2])
  assert.equal(tipMessageId(buildVisiblePath(remaining, { '1': 3 }).messages), 2)
  assert.deepEqual(pruneHiddenLeaves([rows[2]]), [])
})
