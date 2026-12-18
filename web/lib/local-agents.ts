import { apiFetch, apiUrl } from '@/shared/api/client'
import type { CatalogModel, CatalogModelPatch, CatalogProfile } from './model-catalog-types'
import { randomUuid } from './random-uuid'

export type LocalModel = {
  id: string
  name: string
  supported_reasoning_efforts?: string[]
  vision?: boolean
}

export type LocalAgent = {
  id: string
  name: string
  status:
    | 'installed'
    | 'signed_in'
    | 'configured'
    | 'login_required'
    | 'ready'
    | 'unsupported'
    | 'unavailable'
    | 'workspace_unavailable'
    | 'custom'
    | 'quota_exhausted'
  account?: string | null
  plan?: string | null
  version?: string | null
  login_command?: string | null
  binding?: string | null
  models?: LocalModel[]
  capabilities: string[]
}

// Account-bound model IDs only come from discovery. Keep local profiles out
// of generic API-key forms and arbitrary provider/model pairings.
export function isLocalAgentBinding(binding?: string | null): binding is 'codex_cli' {
  return binding === 'codex_cli'
}

export const CLI_PROVIDER_LINKS = new Set(['github_copilot', 'codebuddy'])

export async function discoverLocalAgents(signal: AbortSignal): Promise<LocalAgent[] | null> {
  const response = await apiFetch(apiUrl('/api/settings/local-agents/discover'), {
    method: 'POST',
    headers: { 'X-DeepTutor-Local-Agents': '1' },
    cache: 'no-store',
    signal,
  })
  if ([401, 403, 404].includes(response.status)) return null
  if (!response.ok) throw new Error('Discovery failed')
  const { enabled, agents } = await response.json()
  if (enabled !== true) return null
  if (!Array.isArray(agents)) throw new Error('Invalid discovery response')
  return agents
}

export function localChatModels(agent: LocalAgent): LocalModel[] {
  return agent.status === 'ready' &&
    isLocalAgentBinding(agent.binding) &&
    agent.capabilities?.includes('inference') &&
    Array.isArray(agent.models)
    ? agent.models.filter(model => model.id && model.name)
    : []
}

/** Discovery is read-only. Only offer a save for changes to this exact account and model. */
export function localModelUpdate(saved: CatalogModel, live: LocalModel): CatalogModelPatch | null {
  if (saved.model !== live.id) return null
  const levels = live.supported_reasoning_efforts
  const visionChanged =
    typeof live.vision === 'boolean' &&
    live.vision !== saved.capabilities?.vision &&
    (saved.codex_cli_vision === undefined || saved.capabilities?.vision === saved.codex_cli_vision)
  const levelsChanged = levels && (
    levels.length !== saved.codex_supported_reasoning_levels?.length ||
    levels.some(level => !saved.codex_supported_reasoning_levels?.includes(level))
  )
  if (!visionChanged && !levelsChanged) return null

  // A refresh must not resubmit a stale name, context window, or other unrelated settings.
  const updated: CatalogModelPatch = { id: saved.id, model: saved.model }
  if (visionChanged) {
    updated.codex_cli_vision = live.vision
    updated.capabilities = { ...saved.capabilities, vision: live.vision }
  }
  if (levelsChanged) {
    updated.codex_supported_reasoning_levels = levels
    if (saved.reasoning_effort && !levels.includes(saved.reasoning_effort)) {
      updated.reasoning_effort = ''
    }
  }
  return updated
}

export function localProfile(agent: LocalAgent, model: LocalModel): CatalogProfile {
  if (!isLocalAgentBinding(agent.binding)) throw new Error('Missing local binding')
  // Distinguish the same model saved for two workspaces without persisting an email.
  const account = /^codex-cli\/([a-f0-9]{6})[a-f0-9]+\//.exec(model.id)?.[1]
  return {
    id: `llm-${randomUuid()}`,
    name: `${agent.name} CLI${account ? ` · ${account}` : ''}`,
    binding: agent.binding,
    api_key: '',
    base_url: '',
    api_version: '',
    models: [
      {
        id: `model-${randomUuid()}`,
        name: model.name,
        // Opaque, account-bound identifier. Never replace this with the label.
        model: model.id,
        codex_supported_reasoning_levels: model.supported_reasoning_efforts,
        codex_cli_vision: model.vision,
        capabilities: typeof model.vision === 'boolean' ? { vision: model.vision } : undefined,
      },
    ],
  }
}
