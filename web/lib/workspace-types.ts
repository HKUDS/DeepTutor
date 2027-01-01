export interface WorkspaceResources {
  skills: string[] | null
  mcp: string[] | null
  knowledge_bases: string[] | null
}

export interface ChatWorkspaceRegistration {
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
