import type { StreamEvent } from '@/features/chat/model/protocol'
import { noteGenerationError } from './generation-error'

const HIDDEN = '•••'

/** Remove credentials, and the partly masked ones providers echo back. */
export function redactCredentials(text: string): string {
  return text
    .replace(/\b(bearer|basic)\s+[\w.~+/=*-]{6,}/gi, `$1 ${HIDDEN}`)
    .replace(/\b(?:sk|pk|rk|ak)-[\w*.-]{4,}/gi, HIDDEN)
    .replace(/\bAIza[\w-]{10,}|\beyJ[\w-]+\.[\w-]+(?:\.[\w-]*)?/g, HIDDEN)
    .replace(
      /\b(api[\s_-]?key|access[\s_-]?token|token|secret|password)(["']?\s*(?:provided\s*)?[:=]\s*["']?)[^\s"',;}]+/gi,
      `$1$2${HIDDEN}`
    )
    .replace(/[\w.-]*\*{3,}[\w.*-]*/g, HIDDEN)
}

function httpStatus(message: string): number | null {
  const match = /\bHTTP\s*(\d{3})\b|\bError code:\s*(\d{3})\b/i.exec(message)
  return match ? Number(match[1] ?? match[2]) : null
}

/**
 * What a failed reply says in Dito: a translation key, or text that is already
 * readable. A raw SDK or HTTP payload is replaced by what can be done about it;
 * a sentence the server wrote for the reader only has credentials removed.
 */
export function replyFailureText(message: string): string {
  const status = httpStatus(message)
  const raw = /Error code:|\{\s*["']|Traceback|^\s*HTTP\s*\d{3}/i.test(message)
  if (!raw) return redactCredentials(message)
  if (status === 401 || status === 403)
    return 'The model provider did not accept the saved credentials. Check this connection in Settings, or choose another model and resend.'
  if (status === 429)
    return 'The model provider is rate-limiting or out of quota. Wait a moment or choose another model, then resend.'
  if (status !== null && status >= 500)
    return 'The model provider had a problem on its side. Resend in a moment, or choose another model.'
  if (status !== null && status >= 400 && status !== 402)
    return 'The model provider refused this request. Choose another model, then resend.'
  return redactCredentials(noteGenerationError(message))
}

/** The same message with its error events safe to show; unchanged if it has none. */
export function withReadableErrors<T extends { events?: StreamEvent[] }>(
  message: T,
  t: (key: string) => string
): T {
  if (!message.events?.some(event => event.type === 'error')) return message
  return {
    ...message,
    events: message.events.map(event =>
      event.type === 'error' && event.content
        ? { ...event, content: t(replyFailureText(event.content)) }
        : event
    ),
  }
}

/** Whether a reply got as far as proposing edits, which resending would repeat. */
export function leftSuggestions(events: StreamEvent[] | undefined): boolean {
  return Boolean(
    events?.some(event => event.type === 'tool_call' && event.content === 'note_suggest')
  )
}
