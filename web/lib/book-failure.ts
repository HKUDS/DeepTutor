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
