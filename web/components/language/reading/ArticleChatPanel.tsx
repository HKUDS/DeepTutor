'use client'

import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'
import { MessageSquare, Send, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import ReactMarkdown from 'react-markdown'
import { Button } from '@/shared/ui/Button'
import { readingApi, type ReadingMessage } from '@/lib/language-reading-api'
import styles from './reading.module.css'

export function ArticleChatPanel({
  articleId,
  initialMessages,
  quote,
  clearQuote,
  composerRef,
  active,
}: {
  articleId: string
  initialMessages: readonly ReadingMessage[]
  quote: string | null
  clearQuote: () => void
  composerRef: RefObject<HTMLTextAreaElement | null>
  active: boolean
}) {
  const { t } = useTranslation()
  const [messages, setMessages] = useState(initialMessages)
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const log = useRef<HTMLDivElement>(null)
  const currentQuote = useRef(quote)
  useEffect(() => {
    currentQuote.current = quote
  }, [quote])
  useEffect(() => {
    if (active && log.current) log.current.scrollTop = log.current.scrollHeight
  }, [messages, active])

  async function send(event: FormEvent) {
    event.preventDefault()
    if (busy || !question.trim()) return
    setBusy(true)
    setError('')
    try {
      const exchange = await readingApi.chat(articleId, question.trim(), quote)
      setMessages(history => [...history, ...exchange])
      setQuestion('')
      if (currentQuote.current === quote) clearQuote()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <aside className={styles.chat} aria-labelledby="article-chat-title">
      <h2 id="article-chat-title" className="flex items-center gap-2 font-semibold">
        <MessageSquare size={18} aria-hidden />
        {t('englishReading.chat')}
      </h2>
      <div
        ref={log}
        role="log"
        aria-label={t('englishReading.chatHistory')}
        className={styles.chatLog}
      >
        {messages.length === 0 && (
          <p className="text-sm leading-relaxed text-muted-foreground">
            {t('englishReading.chatHint')}
          </p>
        )}
        {messages.map(message => (
          <div key={message.message_id} className="space-y-1.5 break-words">
            <p className="text-xs font-semibold text-muted-foreground">
              {t(message.role === 'user' ? 'englishReading.you' : 'englishReading.tutor')}
            </p>
            {message.quoted_text && (
              <blockquote className={styles.quote} lang="en">
                {message.quoted_text}
              </blockquote>
            )}
            {message.role === 'assistant' ? (
              <div className={styles.reply}>
                <ReactMarkdown
                  skipHtml
                  unwrapDisallowed
                  allowedElements={[
                    'p',
                    'strong',
                    'em',
                    'blockquote',
                    'ul',
                    'ol',
                    'li',
                    'code',
                    'br',
                  ]}
                >
                  {message.content}
                </ReactMarkdown>
              </div>
            ) : (
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{message.content}</p>
            )}
          </div>
        ))}
      </div>
      <form className="grid gap-2 border-t border-border pt-3" onSubmit={send}>
        {quote && (
          <div className="flex items-start gap-1">
            <blockquote lang="en" className={styles.quote + ' flex-1'}>
              {quote}
            </blockquote>
            <Button
              variant="ghost"
              size="sm"
              onClick={clearQuote}
              aria-label={t('englishReading.removeQuote')}
            >
              <X size={14} />
            </Button>
          </div>
        )}
        <label htmlFor="article-question" className="sr-only">
          {t('englishReading.yourQuestion')}
        </label>
        <textarea
          id="article-question"
          ref={composerRef}
          className={styles.input}
          rows={3}
          value={question}
          placeholder={t('englishReading.yourQuestion')}
          maxLength={6000}
          disabled={busy}
          onChange={event => setQuestion(event.target.value)}
        />
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <Button
          type="submit"
          className="justify-self-end"
          size="sm"
          disabled={!question.trim()}
          loading={busy}
          icon={<Send size={14} />}
        >
          {t('englishReading.send')}
        </Button>
      </form>
    </aside>
  )
}
