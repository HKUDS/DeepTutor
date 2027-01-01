import { extractMessageSegments } from '@/components/chat/home/AskUserOptions'
import type { StreamEvent } from '@/features/chat/model/protocol'
import { shouldAppendEventContent } from '@/lib/stream'

/**
 * A reloaded reply keeps no text events, only how much had been written when
 * each tool ran. The transcript moves such a cut to the next line start, which
 * drops a short heading that follows the narration directly; here the recorded
 * position is used as it is. Saving can insert one space beside each `**` for
 * CJK text, so only a shift that small is taken up.
 */
function afterLastStep(content: string, events: StreamEvent[]): string | null {
  const offsets = events
    .map(event => event.metadata?.assistant_content_offset)
    .filter((offset): offset is number => typeof offset === 'number')
  if (!offsets.length) return null
  // The server counts characters, not UTF-16 units.
  const characters = Array.from(content)
  const before = characters.slice(0, Math.max(...offsets)).join('')
  const rest = content.slice(before.length)
  const shift = before.split('**').length - 1
  const newline = rest.indexOf('\n')
  return newline > 0 && newline <= shift ? rest.slice(newline) : rest
}

/**
 * The closing answer of a reply: what was written after its last tool call or
 * card. A message's `content` also holds what the model said while working
 * ("Let me read the page first"), joined on with no separator.
 *
 * Follows the transcript's own layout, so what lands on the page is what the
 * transcript shows as the answer. Only tool work divides the two: rounds with
 * nothing but reasoning between them are one answer continued.
 */
export function finalAnswer(message: { content: string; events?: StreamEvent[] }): string {
  if (!message.events?.length) return message.content.trim()
  if (!message.events.some(shouldAppendEventContent)) {
    const rest = afterLastStep(message.content, message.events)
    if (rest !== null) return rest.trim()
  }
  const segments = extractMessageSegments(message.events, message.content)
  let start = segments.length
  for (; start > 0; start -= 1) {
    const segment = segments[start - 1]
    if (segment.kind === 'text') continue
    if (
      segment.kind !== 'trace' ||
      segment.events.some(event => event.type === 'tool_call' || event.type === 'tool_result')
    )
      break
  }
  // Nothing to lay out at all: the stored text is the whole answer.
  if (!segments.length) return message.content.trim()
  return segments
    .slice(start)
    .map(segment => (segment.kind === 'text' ? segment.text : ''))
    .join('')
    .trim()
}
