import { FAILURE_CAUSES } from './book-failure'
import type { Block } from './book-types'
import type { BookWsEvent } from './book-ws-operation'

type Fields = Record<string, unknown>
export type AnimationProgress = Fields & {
  state: 'generating' | 'repairing' | 'rendering'
  run_id: string
  page_id: string
  block_id: string
}

// Keep the transient stream separate from persisted chapter snapshots. A late
// finish from an earlier attempt must not clear the active one.
export function reduceAnimationProgress(
  active: AnimationProgress[],
  event: BookWsEvent
): AnimationProgress[] {
  if (event.type === '__reset') return []
  const m = event.metadata as Fields | undefined
  if (
    m?.kind !== 'animation_progress' ||
    typeof m.run_id !== 'string' ||
    typeof m.page_id !== 'string' ||
    typeof m.block_id !== 'string'
  )
    return active
  const rest = active.filter(item => item.page_id !== m.page_id || item.block_id !== m.block_id)
  if (m.state === 'finished') return active.filter(item => item.run_id !== m.run_id)
  if (m.state !== 'generating' && m.state !== 'repairing' && m.state !== 'rendering') return active
  return [
    ...rest,
    { ...m, page_id: m.page_id, block_id: m.block_id, run_id: m.run_id, state: m.state },
  ]
}

export function repairFailure(block: Pick<Block, 'type' | 'status' | 'metadata'>) {
  if (block.type !== 'animation' || block.status !== 'error') return
  const failure = block.metadata?.failure as Fields | undefined
  const data = failure?.diagnostics as Fields | undefined
  if (data?.stage !== 'code_repair') return
  const category = data.cause
  const cause =
    typeof category === 'string' &&
    category !== 'animation_repair_timeout' &&
    Object.hasOwn(FAILURE_CAUSES, category)
      ? category
      : failure?.kind === 'provider_error'
        ? 'provider_error'
        : failure?.kind === 'json_parse' || failure?.kind === 'empty_response'
          ? 'content'
          : undefined
  const timeout = failure?.kind === 'animation_repair_timeout'
  // Keep the existing error presentation when no safe summary explains it.
  if (!timeout && !cause) return
  return {
    cause,
    data,
    timeout,
    retryable: failure?.retryable !== false,
  }
}

// Book metadata can also come from imported/shared books. Only these fields
// may be shown or copied. In particular, never copy the raw exception.
export function repairDetails(data: Fields) {
  const count = (n: unknown) =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 ? n : undefined
  const timestamp = (n: unknown) =>
    typeof n === 'number' && n > 0 && n < 8640000000000 ? n : undefined
  const { model, trigger, finish_reason: finish } = data
  return {
    stage: 'code_repair',
    trigger:
      typeof trigger === 'string' &&
      /^(?:Layout check failed(?: \(\d{1,8} issues?\))?|Manim exited with code -?\d{1,10}|Manim rendering failed|Visual review (?:failed|timed out))\.$/.test(
        trigger
      )
        ? trigger
        : undefined,
    model:
      typeof model === 'string' && /^(?!sk-)(?!.*:\/\/)[\w./:-]{1,120}$/i.test(model)
        ? model
        : undefined,
    attempt: count(data.attempt),
    request: count(data.request),
    timeout_seconds:
      typeof data.timeout_seconds === 'number' &&
      Number.isFinite(data.timeout_seconds) &&
      data.timeout_seconds > 0
        ? data.timeout_seconds
        : undefined,
    reasoning_chars: count(data.reasoning_chars),
    output_chars: count(data.output_chars),
    last_activity: timestamp(data.last_activity),
    failed_at: timestamp(data.failed_at),
    finish_reason:
      typeof finish === 'string' &&
      [
        'stop',
        'length',
        'max_tokens',
        'max_output_tokens',
        'error',
        'content_filter',
        'end_turn',
      ].includes(finish)
        ? finish
        : undefined,
  }
}
