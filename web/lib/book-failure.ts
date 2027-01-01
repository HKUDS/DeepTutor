/** Classifier slug → what to tell the reader. See `generation_error_category`. */
export const FAILURE_CAUSES: Record<string, string> = {
  quota: 'Your model credit or quota ran out.',
  authentication: 'The model credentials were rejected.',
  rate_limit: 'The model provider was rate-limiting the requests.',
  missing_dependency:
    'Some block types need an optional package that is not installed. Leave those types out of the book, or install the extra.',
  animation_repair_timeout: 'Animation code repair exceeded the local time limit.',
  provider: 'The model provider was unreachable or timed out.',
  provider_error: 'The provider returned an error. Check the address or try again later.',
  content: 'The model returned something the block could not read.',
}

export interface BookRequestFailure {
  /** What to tell the reader; a translation key. */
  message: string
  /** Whether the model settings are the likely place to fix it. */
  checkModel: boolean
}

/**
 * What to say when a request of the new-book flow fails.
 *
 * The model layer reports the provider's reply inside the message
 * (`Error: HTTP 400: {…}`) and nowhere else, so the status is read from there.
 * This only picks the advice: the original text stays on screen as details.
 */
export function describeBookRequestFailure(error: unknown): BookRequestFailure {
  const text = error instanceof Error ? error.message : String(error)
  const status = Number(/\bHTTP (\d{3})\b/.exec(text)?.[1] ?? 0)
  if (status === 401 || status === 403)
    return {
      message:
        'The model service rejected the credentials. Check the model settings, then try again.',
      checkModel: true,
    }
  if (status === 402 || status === 429)
    return {
      message:
        'The model service is limiting requests or out of quota. Wait a moment or check the model settings, then try again.',
      checkModel: true,
    }
  if (status === 408 || status >= 500 || /timed? ?out|WebSocket/i.test(text))
    return {
      message: 'The service could not be reached or timed out. Try again in a moment.',
      checkModel: false,
    }
  if (status >= 400)
    return {
      message:
        'The model service did not accept the request. Check the model settings, then try again.',
      checkModel: true,
    }
  return {
    message: 'Something went wrong. If trying again does not help, the details below show why.',
    checkModel: false,
  }
}
