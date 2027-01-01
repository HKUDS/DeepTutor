import { describe, expect, it } from 'vitest'
import { buildVisiblePath, selectMessageBranch } from '@/lib/message-branches'

describe('chat message links', () => {
  it.each([
    [2, 1, 3, 4],
    ['pb_answer', 'pb_question', 'pb_other', 'pb_other_answer'],
  ])('reveals the requested message without changing saved branches', (target, question, other, otherAnswer) => {
    const messages = [
      { id: question, parentMessageId: null },
      { id: target, parentMessageId: question },
      { id: other, parentMessageId: null },
      { id: otherAnswer, parentMessageId: other },
    ]
    const saved = { null: other }
    const selection = selectMessageBranch(messages, saved, String(target))
    expect(selection).not.toBeNull()
    expect(buildVisiblePath(messages, selection!).messages.map(message => message.id)).toEqual([question, target])
    expect(saved).toEqual({ null: other })
  })
})
