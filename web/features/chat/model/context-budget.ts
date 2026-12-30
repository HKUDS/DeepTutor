import type { LLMOption } from '@/lib/llm-options'

export type ContextBudgetSegment = { key: string; tokens: number }

export type ContextBudget = {
  window: number
  window_estimated?: boolean
  used_tokens: number
  free_tokens: number
  planned_window?: number
  input_tokens?: number
  output_target?: number
  reserved_output_tokens?: number
  safety_margin_tokens?: number
  available_tokens?: number
  window_source?: LLMOption['context_window_source']
  calibrated?: boolean
  task_state?: string
  model?: string
  reasoning_effort?: string
  counter?: string
  deferred_tool_count?: number
  segments: ContextBudgetSegment[]
}

// Subscribe only the gauge. Typing must not rerender the composer's entire
// toolbar or send any draft text to the server.
export function createBudgetDraft() {
  let text = ''
  const listeners = new Set<() => void>()
  return {
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    snapshot: () => text,
    update(next: string) {
      if (text === next) return
      text = next
      listeners.forEach(notify => notify())
    },
  }
}

/** Local approximation only. Bound the scan on large pastes, and avoid
 * treating a CJK character as a quarter of a token. */
export function estimateDraftTokens(text: string): number {
  if (!text.length) return 0
  const sample = text.length > 8192 ? text.slice(0, 4096) + text.slice(-4096) : text
  let units = 0
  for (let i = 0; i < sample.length; i++) {
    units += sample.charCodeAt(i) <= 127 ? 1 : 4
  }
  return Math.ceil((units / 4) * (text.length / sample.length))
}

export function estimateAttachments(files: readonly { type: string; text?: string }[]) {
  // Match the history planner's image allowance. File bytes are not prompt
  // text; the server decides which excerpts to include after admission.
  return files.reduce(
    (sum, file) => sum + (file.type === 'image' ? 4096 : estimateDraftTokens(file.text ?? '')),
    0
  )
}

function tokens(value: number | undefined, fallback = 0): number {
  return value != null && Number.isFinite(value) && value >= 0 ? Math.floor(value) : fallback
}

/** Project only what changed since the last request. Never mutate the event
 * or relabel the original breakdown as a measurement of a different model. */
export function projectBudget(
  budget: ContextBudget | null,
  option: LLMOption | null,
  draft: number,
  historyDelta = 0
) {
  const previousInput = tokens(budget?.input_tokens, tokens(budget?.used_tokens))
  const previousWindow = budget
    ? tokens(budget.planned_window) || tokens(budget.window) || Math.max(previousInput, 1)
    : 0
  // A raw model capacity is not a configured agent window. Only use that
  // legacy field when projecting an actual measurement from an older server.
  const selectedWindow =
    tokens(option?.effective_context_window) || (budget ? tokens(option?.context_window) : 0)
  const modelChanged =
    !!option &&
    (!budget ||
      option.model !== budget.model ||
      (!!selectedWindow && selectedWindow !== previousWindow) ||
      (!!option.output_target &&
        !!budget.output_target &&
        option.output_target !== budget.output_target))
  const projected = !budget || modelChanged || draft > 0 || historyDelta !== 0
  const window = modelChanged && selectedWindow ? selectedWindow : previousWindow
  const input = (budget ? Math.max(0, previousInput + historyDelta) : 0) + draft
  const planned = !!budget?.planned_window || !!option?.effective_context_window
  const margin =
    modelChanged || budget?.safety_margin_tokens === undefined
      ? planned
        ? window - Math.floor(window * 0.9)
        : 0
      : tokens(budget.safety_margin_tokens)
  const headroom = Math.max(0, window - margin - input)
  const target = tokens(
    modelChanged ? option.output_target : budget?.output_target,
    tokens(budget?.output_target, tokens(budget?.reserved_output_tokens))
  )
  const reserved = projected ? Math.min(target, headroom) : tokens(budget.reserved_output_tokens)
  const available = projected
    ? Math.max(0, headroom - reserved)
    : tokens(budget.available_tokens, tokens(budget.free_tokens, Math.max(0, headroom - reserved)))
  return {
    previousInput,
    previousWindow,
    projected,
    window,
    input,
    margin,
    reserved,
    available,
    model: modelChanged ? option.model : budget?.model,
    source: modelChanged ? option.context_window_source : budget?.window_source,
    unknownWindow: modelChanged ? !selectedWindow : budget?.window_estimated,
    effort: modelChanged ? option.reasoning_effort : budget?.reasoning_effort,
    constrained: input + margin + target > window,
  }
}
