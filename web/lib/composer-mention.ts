export interface Mention {
  /** Where the `@` is in the text. */
  start: number
  /** What has been typed after it, up to the caret. */
  query: string
}

/**
 * The `@…` the caret is in, if any.
 *
 * It opens after a space or straight after Chinese text, which has no spaces
 * to type, but not inside a word: `name@example.com` is an address.
 */
export function mentionAt(value: string, caret: number): Mention | null {
  const match = /(?:^|[^\w.+-])@([^\s@]*)$/.exec(value.slice(0, caret))
  return match ? { start: caret - match[1].length - 1, query: match[1] } : null
}

/** The text without the `@…` the caret is in, and where the caret goes. */
export function withoutMention(value: string, caret: number): { value: string; caret: number } {
  const mention = mentionAt(value, caret)
  if (!mention) return { value, caret }
  return { value: value.slice(0, mention.start) + value.slice(caret), caret: mention.start }
}
