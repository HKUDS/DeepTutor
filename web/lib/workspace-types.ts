export interface WorkspaceResources {
  skills: string[] | null
  mcp: string[] | null
  knowledge_bases: string[] | null
}

export type WorkspaceChatDefaults = {
  // Missing values inherit. Empty persona and empty consult opt out independently.
  persona?: string
  consult?: { knowledge_bases?: string[]; consult_partner_id?: string }
  subagent_consult_budget?: number
}

export interface ChatWorkspaceRegistration {
  chat_defaults?: WorkspaceChatDefaults
  instructions?: string
  resources?: WorkspaceResources
  workspace_id: string
  kind: 'system' | 'general' | 'workspace'
  follows_root: boolean
  display_name: string
  path: string
  archived: boolean
  created_at: string
  status: 'ready' | 'invalid'
  error: string
}
