import type {
  SchemaCompactHistoryRequest,
  SchemaContextSummaryResponse,
} from '@/contracts/generated/api'
import type { LLMSelection } from '@/features/chat/model/protocol'
import { scopedUrl } from '@/lib/workspace-scope'
import { requestJson } from '@/shared/api/client'

export interface ContextBranch {
  sessionId: string
  workspaceId: string
  leafMessageId: number | string
  language: string
}

export type ContextSummary = SchemaContextSummaryResponse

/** Read or compact the branch on screen, even when another tab selects a
 * different workspace or the last row in the flat transcript is a sibling. */
export function requestContextSummary(
  branch: ContextBranch,
  action: 'view' | 'compact',
  selection: LLMSelection | null,
  signal: AbortSignal
) {
  const base = '/api/sessions/' + encodeURIComponent(branch.sessionId)
  const params = new URLSearchParams({ leaf_message_id: String(branch.leafMessageId) })
  const compact = action === 'compact'
  const url = scopedUrl(
    base + (compact ? '/compact' : '/context-summary?' + params),
    branch.workspaceId
  )
  return requestJson<ContextSummary>(url, {
    scope: 'session',
    signal,
    cache: 'no-store',
    ...(compact && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        leaf_message_id: branch.leafMessageId,
        language: branch.language,
        llm_selection: selection
          ? {
              profile_id: selection.profile_id,
              model_id: selection.model_id,
              reasoning_effort: selection.reasoning_effort ?? null,
            }
          : null,
      } satisfies SchemaCompactHistoryRequest),
    }),
  })
}
