import test from 'node:test'
import assert from 'node:assert/strict'
import {
  answerAttachment,
  fitsAnswerBudget,
  readAnswerAttachment,
} from '../features/chat/inline-answers/answer-attachment'
import { hasAnswerMarker, splitAnswerMarkers } from '../features/chat/inline-answers/markers'

test('checks each card and the full turn budget in Unicode code points before sending', () => {
  const card = { question_id: 'q1', question: 'How?', answer: '🧪'.repeat(20_000) }
  assert.ok(fitsAnswerBudget([card]))
  assert.equal(fitsAnswerBudget([{ ...card, answer: card.answer + 'a' }]), false)
  assert.ok(fitsAnswerBudget([card, { ...card, question_id: 'q2', answer: 'a'.repeat(19_988) }]))
  assert.equal(fitsAnswerBudget([card, { ...card, question_id: 'q2' }]), false)
})

test('splits answer markers out of the surrounding prose', () => {
  const parts = splitAnswerMarkers(
    'Question one?\n\n[[answer:q1]]\n\nQuestion two?\n[[answer:q2]]\n'
  )

  assert.deepEqual(parts, [
    { type: 'text', content: 'Question one?\n\n' },
    { type: 'answer', id: 'q1' },
    { type: 'text', content: '\n\nQuestion two?\n' },
    { type: 'answer', id: 'q2' },
    { type: 'text', content: '\n' },
  ])
  assert.equal(hasAnswerMarker('no marker here'), false)
  assert.equal(hasAnswerMarker('[[answer:q3]]'), true)
})

test('retains an opaque question anchor in pending and saved answers', () => {
  const payload = {
    question_id: 'q1',
    question: 'Why?',
    answer: 'Because.',
    source_message_id: 'pb_source',
  }
  assert.deepEqual(readAnswerAttachment(answerAttachment(payload)), payload)
  assert.deepEqual(readAnswerAttachment({
    type: 'answer',
    extracted_text: JSON.stringify(payload),
  }), payload)
})

test('round-trips an attached answer through its wire attachment', () => {
  const attachment = answerAttachment({
    question_id: 'q1',
    question: 'What is pH?',
    answer: '12.26',
    source_message_id: 7,
  })

  assert.equal(attachment.type, 'answer')
  assert.deepEqual(readAnswerAttachment(attachment), {
    question_id: 'q1',
    question: 'What is pH?',
    answer: '12.26',
    source_message_id: 7,
  })
})
