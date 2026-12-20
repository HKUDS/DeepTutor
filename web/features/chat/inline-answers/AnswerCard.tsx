'use client'

import type { MessageId } from '@/lib/message-branches'
import { useEffect, useRef, useState } from 'react'
import { Link2, MessageSquare } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { answerSnippet } from './answer-attachment'
import {
  answerAnchorId,
  inlineAnswerKey,
  questionAnchorId,
  scrollToAnchor,
  useInlineAnswers,
} from './context'

/**
 * The answer field the assistant can place in its own reply with
 * `[[answer:q1]]`. It is a card, not a chat composer: "Attach" puts the answer
 * on the learner's next message, and the card collapses to a link to that
 * answer. The model never pauses.
 */
export function AnswerCard({
  messageId,
  questionId,
  question = '',
  disabled = false,
}: {
  messageId?: MessageId
  questionId: string
  question?: string
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const inline = useInlineAnswers()
  const key = inlineAnswerKey(questionId, messageId)
  const editor = inline?.editor
  const [localText, setLocalText] = useState('')
  const text = editor ? (editor.drafts.get(key)?.answer ?? '') : localText
  const attached = inline?.attached.get(key)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) return
    textarea.style.height = 'auto'
    textarea.style.height = `${Math.min(textarea.scrollHeight, 240)}px`
  }, [text, attached])

  if (!inline) return null

  const locked = disabled || editor?.busy
  const armed = !locked && text.trim().length > 0
  const payload = (answer: string) => ({
    question_id: questionId,
    question: question.trim(),
    answer,
    source_message_id: messageId,
  })
  const anchor = questionAnchorId(messageId, questionId)

  if (attached) {
    const attachedQuestion = attached.question || question
    return (
      <div
        id={anchor}
        data-answer-question={questionId}
        className="my-2 w-full scroll-mt-24"
      >
        <button
          type="button"
          onClick={() => scrollToAnchor(attached.queuedId
            ? `queued-${attached.queuedId}`
            : answerAnchorId(attached.messageId, questionId, messageId))}
          className="group flex w-full items-start gap-2 rounded-lg border border-[var(--border)]/70 bg-[var(--card)] px-2.5 py-1.5 text-left text-[12.5px] text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--foreground)]/25 hover:bg-[var(--secondary)]"
        >
          <Link2
            size={13}
            strokeWidth={1.8}
            className="mt-0.5 shrink-0 text-[var(--muted-foreground)]"
          />
          <span className="min-w-0 flex-1">
            {attachedQuestion ? (
              <span className="block truncate text-[11px] leading-tight text-[var(--muted-foreground)]">
                {attachedQuestion}
              </span>
            ) : null}
            <span className="block truncate">
              <span className="text-[var(--muted-foreground)]">{t('Answer')} · </span>
              {answerSnippet(attached.answer)}
            </span>
          </span>
        </button>
      </div>
    )
  }

  return (
    <div
      id={anchor}
      data-answer-question={questionId}
      className="relative my-3 w-full scroll-mt-24 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] shadow-[0_10px_30px_-18px_rgba(0,0,0,0.35)]"
    >
      <div className="flex items-center gap-2 px-3 pt-2.5 pr-24 text-[12px] font-semibold text-[var(--foreground)]">
        <span className="grid h-5 w-5 shrink-0 place-items-center rounded-md bg-[var(--secondary)] text-[var(--primary)]">
          <MessageSquare size={12} strokeWidth={2} />
        </span>
        {t('Answer')}
      </div>
      <textarea
        ref={textareaRef}
        value={text}
        onChange={event => {
          const next = event.target.value
          if (editor) editor.edit(payload(next))
          else setLocalText(next)
        }}
        placeholder={t('Type your reply…')}
        aria-label={t('Your answer')}
        rows={4}
        disabled={locked}
        className="max-h-[240px] min-h-[96px] w-full resize-none overflow-y-auto bg-transparent px-3 pb-3 pt-2 text-[13.5px] leading-relaxed text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]/80 disabled:opacity-60"
      />
      <div
        aria-hidden="true"
        className={`h-1 w-full transition-opacity duration-200 ${
          armed ? "opacity-40" : "opacity-20"
        }`}
        style={{
          background:
            "linear-gradient(90deg, var(--primary), transparent 30%, transparent 70%, var(--primary))",
        }}
      />
      <button
        type="button"
        onClick={() => {
          if (armed) inline.attach(payload(text.trim()))
        }}
        disabled={!armed}
        className="absolute right-2.5 top-2 rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
      >
        {t('Attach')}
      </button>
    </div>
  )
}
