'use client'

import { usePathname } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { useActiveWorkspaceId } from '@/hooks/useActiveWorkspaceId'
import { useChatWorkspaces } from '@/hooks/useChatWorkspaces'
import { selectWorkspace } from '@/lib/workspace-scope'
import { switchDestination } from '@/components/sidebar/page-sections'

/** The workspace this URL is scoped to, the ones it can switch to, and the switch. */
export function useWorkspaceChoices() {
  const { t } = useTranslation()
  const pathname = usePathname() ?? '/'
  const active = useActiveWorkspaceId()
  const { workspaces, pending, error, missingLabel, retry } = useChatWorkspaces()
  const current = workspaces.find(row => row.workspace_id === active)
  const currentName = active ? (current?.display_name ?? t(missingLabel)) : t('General workspace')
  const offered = workspaces.filter(row => !row.archived && (row.workspace_id === active || row.status === 'ready'))
  // Still loading, failed or gone: the current workspace keeps its place, so
  // the menu never opens on General and a stray Enter cannot switch to it.
  const unlisted = Boolean(active) && !offered.some(row => row.workspace_id === active)
  const choices = [
    { workspace_id: '', display_name: t('General workspace') },
    ...(unlisted ? [{ workspace_id: active, display_name: currentName }] : []),
    ...offered,
  ]
  const choose = (workspaceId: string) => {
    if (workspaceId !== active) void selectWorkspace(workspaceId, switchDestination(pathname))
  }
  return { active, current, currentName, choices, unlisted, choose, pending, error, retry }
}
