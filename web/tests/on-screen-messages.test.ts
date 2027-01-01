import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'

import type { MessageItem } from '@/features/chat/ChatStateAdapter'
import { onScreenMessages } from '@/lib/message-branches'

// The learner asked, then edited the question: two branches at the root.
const edited: MessageItem[] = [
  { id: 1, parentMessageId: null, role: 'user', content: 'First wording' },
  { id: 2, parentMessageId: 1, role: 'assistant', content: 'First answer' },
  { id: 3, parentMessageId: null, role: 'user', content: 'Edited wording' },
  { id: 4, parentMessageId: 3, role: 'assistant', content: 'Edited answer' },
]

const ids = (messages: MessageItem[]) => messages.map(message => message.id)

test('the newest branch leaves out the abandoned one', () => {
  assert.deepEqual(ids(onScreenMessages(edited, { null: 3 })), [3, 4])
  assert.deepEqual(ids(onScreenMessages(edited, undefined)), [3, 4])
})

test('switching back to an older version exports that version', () => {
  assert.deepEqual(ids(onScreenMessages(edited, { null: 1 })), [1, 2])
})

test('legacy rows without parent ids are all kept', () => {
  const legacy: MessageItem[] = [
    { id: 'a', role: 'user', content: 'Question' },
    { id: 'b', parentMessageId: null, role: 'assistant', content: 'Answer' },
  ]
  assert.deepEqual(onScreenMessages(legacy, {}), legacy)
})

test('workspaces never download the flat message list', () => {
  for (const file of [
    'features/chat/components/ChatWorkspace.tsx',
    'components/reading/workspace/ReadingCompanion.tsx',
  ]) {
    assert.doesNotMatch(
      readFileSync(path.join(process.cwd(), file), 'utf8'),
      /downloadChatMarkdown\(\s*state\.messages\b/,
      file
    )
  }
})
