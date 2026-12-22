'use client'

import Tooltip from "@/shared/ui/Tooltip";
import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import dynamic from 'next/dynamic'
import { Archive, ArchiveRestore, FileText, Folder, FolderInput, Globe2, Pencil, Plus, Settings2, FolderOpen, FolderMinus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { SettingSection, SettingsPageHeader, inputClass, subPanelClass } from '@/components/settings/shared'
import { WorkspaceResourcePicker } from '@/components/workspaces/WorkspaceResourcePicker'
import { WorkspaceInstructionsField } from '@/components/workspaces/WorkspaceInstructionsField'
import { WorkspaceFileManager } from '@/components/workspaces/WorkspaceFileManager'
import { SystemWorkspaceSnapshot } from '@/components/workspaces/SystemWorkspaceSnapshot'
import {
  getWorkspaceCatalog, saveWorkspace, migrateWorkspace, workspaceChatHref, inheritedWorkspaceResources,
  previewWorkspaceRemoval, removeWorkspace, type WorkspaceRemovalPreview,
  type WorkspaceCatalog, type ChatWorkspaceRegistration,
} from '@/lib/workspaces-api'

type RunAction = (action: () => Promise<unknown>) => Promise<boolean>
const ServerFolderPicker = dynamic(() => import('@/components/workspaces/ServerFolderPicker').then(module => module.ServerFolderPicker), { ssr: false })
const actionClass = 'inline-flex items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 text-xs text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-50'
const primaryClass = 'inline-flex items-center justify-center gap-1.5 rounded-lg bg-[var(--foreground)] px-3 py-2 text-sm text-[var(--background)] disabled:opacity-50'

function WorkspaceRow({ row, run, busy }: { row: ChatWorkspaceRegistration; run: RunAction; busy: boolean }) {
  const { t } = useTranslation()
  const [removal, setRemoval] = useState<WorkspaceRemovalPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const previewRemoval = async () => {
    setPreviewing(true)
    setPreviewError('')
    try {
      setRemoval(await previewWorkspaceRemoval(row.workspace_id))
    } catch (err) {
      setPreviewError(err instanceof Error ? err.message : String(err))
    } finally {
      setPreviewing(false)
    }
  }
  const [resourcesOpen, setResourcesOpen] = useState(false)
  const [instructionsOpen, setInstructionsOpen] = useState(false)
  const [instructions, setInstructions] = useState(row.instructions ?? '')
  const [resources, setResources] = useState(row.resources ?? inheritedWorkspaceResources())
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(row.display_name)
  const [moving, setMoving] = useState(false)
  const [filesOpen, setFilesOpen] = useState(false)
  const [destination, setDestination] = useState('')
  const toggleArchive = async () => {
    const updated = await run(() => saveWorkspace({ archived: !row.archived }, row.workspace_id))
    if (updated && !row.archived) {
      setInstructionsOpen(false)
      setResourcesOpen(false)
    }
  }
  const custom = row.kind === 'workspace'
  const Icon = row.kind === 'system' ? Settings2 : row.kind === 'general' ? Globe2 : Folder
  const label = row.kind === 'system' ? t('System workspace') : row.kind === 'general' ? t('Default workspace') : row.display_name
  return (
    <article aria-label={label} className="group min-w-0 border-b border-[var(--border)] py-4 last:border-b-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Icon size={18} strokeWidth={1.6} className="shrink-0 text-[var(--muted-foreground)]" />
        <h3 className="min-w-0 flex-1 break-words text-[14px] font-medium">{label}</h3>
        {row.archived && <span className="text-xs text-[var(--muted-foreground)]">{t('Archived')}</span>}
        <div className="flex w-full max-w-full flex-wrap items-center gap-0.5 sm:w-auto sm:opacity-0 sm:transition-opacity sm:group-hover:opacity-100 sm:group-focus-within:opacity-100">
          {row.kind !== 'system' && !row.archived && row.status === 'ready' && !busy && (
            <Link className={actionClass} href={row.kind === 'general' ? '/chat?dt_workspace=' : workspaceChatHref(row.workspace_id)}>
              <Plus size={14} />{t('New chat')}
            </Link>
          )}
          {row.kind !== 'system' && !row.archived && <button type="button" className={actionClass} onClick={() => setFilesOpen(true)}><FolderOpen size={14} />{t('Manage files')}</button>}
          {row.kind !== 'system' && !row.archived && <button type="button" className={actionClass} onClick={() => { setResources(row.resources ?? inheritedWorkspaceResources()); setResourcesOpen(!resourcesOpen) }}><Settings2 size={14} />{t('Assigned resources')}</button>}
          {row.kind !== 'system' && !row.archived && <button type="button" className={actionClass} aria-expanded={instructionsOpen} onClick={() => { setInstructions(row.instructions ?? ''); setInstructionsOpen(!instructionsOpen) }}><FileText size={14} />{t('Workspace instructions')}</button>}
          <div className="flex items-center gap-0.5">
            {custom && <Tooltip label={t('Rename workspace')} side="top">
              <button type="button" className={actionClass} aria-label={t('Rename workspace')} onClick={() => { setName(row.display_name); setEditing(!editing); setMoving(false) }}><Pencil size={14} /></button>
            </Tooltip>}
            <Tooltip label={t('Move folder')} side="top">
              <button type="button" className={actionClass} aria-label={t('Move folder')}  onClick={() => { setMoving(!moving); setEditing(false); setDestination('') }}><FolderInput size={14} /></button>
            </Tooltip>
            {custom && <Tooltip label={row.archived ? t('Restore workspace') : t('Archive workspace')} side="top">
              <button type="button" className={actionClass} aria-label={row.archived ? t('Restore workspace') : t('Archive workspace')} onClick={toggleArchive}>{row.archived ? <ArchiveRestore size={14} /> : <Archive size={14} />}</button>
            </Tooltip>}
            {custom && row.archived && activeWorkspaceId() !== row.workspace_id && (
              <Tooltip label={t('Remove workspace')} side="top">
                <button type="button" className={actionClass} disabled={previewing} aria-busy={previewing}
                  aria-label={t('Remove workspace')} onClick={previewRemoval}><FolderMinus size={14} /></button>
              </Tooltip>
            )}
          </div>
        </div>
      </div>
      <div className="mt-1.5 min-w-0 sm:pl-[30px]">
        {!custom && <p className="mb-2 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">{row.kind === 'system' ? t('Sanitized configuration snapshots, Skill files and MCP inventory. API keys and tokens remain in private configuration.') : t('Conversations without a selected workspace share files in this folder.')}</p>}
        <p className="select-all break-all font-mono text-[11.5px] leading-relaxed text-[var(--muted-foreground)]">{row.path}</p>
        {row.archived && <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t('Archived. Existing conversations and files are kept.')}</p>}
        {!row.archived && instructionsOpen && (
          <form className={`${subPanelClass} mt-3 space-y-3 p-4`} onSubmit={async event => { event.preventDefault(); if (await run(() => saveWorkspace({ instructions }, row.workspace_id))) setInstructionsOpen(false) }}>
            <WorkspaceInstructionsField value={instructions} onChange={setInstructions} />
            <div className="flex gap-2"><button type="submit" className={primaryClass}>{t('Save')}</button><button type="button" className={actionClass} onClick={() => setInstructionsOpen(false)}>{t('Cancel')}</button></div>
          </form>
        )}
        {!row.archived && resourcesOpen && (
          <form className={`${subPanelClass} mt-3 space-y-3 p-4`} onSubmit={async event => { event.preventDefault(); if (await run(() => saveWorkspace({ resources }, row.workspace_id))) setResourcesOpen(false) }}>
            <WorkspaceResourcePicker value={resources} onChange={setResources} workspaceId={row.workspace_id} />
            <p className="text-xs text-[var(--muted-foreground)]">{t('Changes apply to subsequent turns. Existing conversations and files are kept.')}</p>
            <div className="flex gap-2"><button type="submit" className={primaryClass}>{t('Save')}</button><button type="button" className={actionClass} onClick={() => setResourcesOpen(false)}>{t('Cancel')}</button></div>
          </form>
        )}
        {editing && (
          <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={async event => { event.preventDefault(); if (await run(() => saveWorkspace({ name: name.trim() }, row.workspace_id))) setEditing(false) }}>
            <label className="min-w-0 flex-1 text-xs">{t('Workspace name')}<input autoFocus className={`${inputClass} mt-1`} value={name} onChange={event => setName(event.target.value)} maxLength={100} required /></label>
            <button className={primaryClass} disabled={!name.trim()} type="submit">{t('Save')}</button>
            <button className={actionClass} type="button" onClick={() => setEditing(false)}>{t('Cancel')}</button>
          </form>
        )}
        {moving && (
          <form className={`${subPanelClass} mt-3 space-y-3 p-4`} onSubmit={async event => { event.preventDefault(); if (await run(() => migrateWorkspace(destination.trim(), row.workspace_id))) setMoving(false) }}>
            <p className="text-xs text-[var(--muted-foreground)]">{row.follows_root ? t('Follows root') : t('Custom location')}</p>
            <label className="block text-xs">{t('New storage folder')}<input autoFocus className={`${inputClass} mt-1 font-mono`} value={destination} onChange={event => setDestination(event.target.value)} required placeholder={t('Enter a destination folder that does not exist yet')} /></label>
            <p className="text-xs leading-relaxed text-[var(--muted-foreground)]">{t('Copy and verify before switching. The workspace ID and conversation bindings stay unchanged; the old folder is kept as a backup.')}</p>
            <div className="flex gap-2"><button type="submit" disabled={!destination.trim()} className={primaryClass}>{t('Start migration')}</button><button type="button" className={actionClass} onClick={() => setMoving(false)}>{t('Cancel')}</button></div>
          </form>
        )}
        {row.error && <p role="alert" className="mt-2 text-xs text-[var(--destructive)]">{row.error}</p>}
        {row.kind === 'system' && <SystemWorkspaceSnapshot />}
      </div>
      {row.archived && previewError && <p role="alert" className="mt-2 text-xs text-[var(--destructive)]">{previewError}</p>}
      {row.archived && removal && (
        <ConfirmDialog
          open
          title={t('Remove workspace')}
          confirmLabel={t('Remove')}
          tone="danger"
          busy={busy}
          onCancel={() => setRemoval(null)}
          onConfirm={() => {
            setRemoval(null)
            void run(() => removeWorkspace(row.workspace_id, removal))
          }}
        >
          <p className="break-words font-medium text-[var(--foreground)]">{removal.display_name}</p>
          <p className="mt-1 max-h-28 select-all overflow-auto break-all font-mono text-xs">{removal.path}</p>
          <dl className="my-3 grid grid-cols-[1fr_auto] gap-x-2">
            <dt>{t('Conversations')}</dt><dd>{removal.conversations}</dd>
            <dt>{t('Files')}</dt><dd>{removal.files}</dd>
          </dl>
          <p>{t('The folder and its files stay on disk. You will no longer be able to open these conversations in DeepTutor, including from History or Archive.')}</p>
        </ConfirmDialog>
      )}
      {filesOpen && (
        <WorkspaceFileManager
          workspaceId={row.workspace_id}
          workspaceName={row.display_name}
          open={filesOpen}
          onClose={() => setFilesOpen(false)}
        />
      )}
    </article>
  )
}

export default function WorkspaceSettingsSection() {
  const { t } = useTranslation()
  const [catalog, setCatalog] = useState<WorkspaceCatalog | null>(null)
  const [rootDraft, setRootDraft] = useState<string | null>(null)
  const root = rootDraft ?? catalog?.root ?? ''
  const [busy, setBusy] = useState(false)
  const [creating, setCreating] = useState(false)
  const [browsing, setBrowsing] = useState(false)
  const [resources, setResources] = useState(inheritedWorkspaceResources)
  const [instructions, setInstructions] = useState('')
  const [name, setName] = useState('')
  const [path, setPath] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const refresh = useCallback(async () => {
    const next = await getWorkspaceCatalog()
    setCatalog(next)
    setError('')
  }, [])
  useEffect(() => { void refresh().catch(err => setError(String(err.message))) }, [refresh])
  const run: RunAction = async action => {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await action()
      await refresh()
      setNotice(t('Workspace updated.'))
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      return false
    } finally { setBusy(false) }
  }
  return (
    <div>
      <SettingsPageHeader title={t('Workspaces')} description={t('Keep conversations, learning materials and progress together in one workspace.')} actions={
        <button type="button" disabled={busy || !catalog} onClick={() => setCreating(!creating)} className={primaryClass}><Plus size={15} />{t('New workspace')}</button>
      } />
      {error && <div role="alert" className="mb-4 rounded-lg border border-[var(--destructive)] p-3 text-sm text-[var(--destructive)]">{error}{!catalog && <button className="ml-3 underline" onClick={() => void refresh().catch(err => setError(String(err.message)))}>{t('Retry')}</button>}</div>}
      {(busy || notice) && <p role="status" className="mb-4 text-sm text-[var(--muted-foreground)]">{busy ? t('Working. Migration copies and verifies your files; please wait…') : notice}</p>}
      {!catalog ? (!error && <div aria-busy="true" className="h-44 animate-pulse rounded-xl bg-[var(--muted)]" />) : (
        <fieldset disabled={busy} className="min-w-0 disabled:opacity-70">
          <SettingSection title={t('Custom workspaces')} description={t('Books, Mastery Path, Reading, Watching and conversations are isolated by workspace.')}>
            {creating && (
              <form className={`${subPanelClass} my-4 space-y-3 p-4 sm:p-5`} onSubmit={async event => {
                event.preventDefault()
                if (await run(() => saveWorkspace({ name: name.trim(), resources, ...(instructions.trim() ? { instructions } : {}), ...(path.trim() ? { path: path.trim() } : {}) }))) { setName(''); setPath(''); setInstructions(''); setResources(inheritedWorkspaceResources()); setCreating(false) }
              }}>
                <label className="block text-sm">{t('Workspace name')}<input autoFocus className={`${inputClass} mt-1`} value={name} onChange={event => setName(event.target.value)} required maxLength={100} placeholder={t('e.g. Probability')} /></label>
                <label className="block text-sm">{t('Existing folder path (optional)')}<input className={`${inputClass} mt-1 font-mono`} value={path} onChange={event => setPath(event.target.value)} placeholder={t('Leave empty to create under root')} /></label>
                <button type="button" className={actionClass} onClick={() => setBrowsing(true)}><Folder size={15} />{t('Choose a server folder')}</button>
                <p className="text-xs leading-relaxed text-[var(--muted-foreground)]">{t('Place files in the folder for the agent to read. Generated files go into outputs/.')}</p>
                <WorkspaceInstructionsField value={instructions} onChange={setInstructions} />
                <WorkspaceResourcePicker value={resources} onChange={setResources} />
                <div className="flex gap-2"><button type="submit" disabled={!name.trim()} className={primaryClass}>{t('Create workspace')}</button><button type="button" className={actionClass} onClick={() => setCreating(false)}>{t('Cancel')}</button></div>
              </form>
            )}
            {catalog.workspaces.filter(row => row.kind === 'workspace').map(row => <WorkspaceRow key={row.workspace_id} row={row} run={run} busy={busy} />)}
            {!catalog.workspaces.some(row => row.kind === 'workspace') && !creating && <div className="flex flex-col items-center gap-3 py-10 text-center text-[var(--muted-foreground)]"><Folder size={28} strokeWidth={1.2} /><p className="max-w-sm text-sm leading-relaxed">{t('Create a workspace for a topic or project so related conversations share its files.')}</p></div>}
          </SettingSection>
          <SettingSection title={t('Built-in workspaces')}>
            {catalog.workspaces.filter(row => row.kind !== 'workspace').map(row => <WorkspaceRow key={row.workspace_id} row={row} run={run} busy={busy} />)}
          </SettingSection>
          <SettingSection title={t('Storage location')} description={t('Workspaces default to root / workspace ID. Changing root migrates folders that follow it; custom locations stay in place. Remote deployments use server folders.')}>
            <form className="space-y-3 py-4" onSubmit={async event => {
              event.preventDefault()
              if (await run(() => migrateWorkspace(root.trim()))) setRootDraft(null)
            }}>
              <label className="block text-sm">{t('Workspace root folder')}<input className={`${inputClass} mt-2 font-mono`} value={root} onChange={event => setRootDraft(event.target.value === catalog.root ? null : event.target.value)} required /></label>
              {root.trim() !== catalog.root && <div className="flex flex-wrap items-center gap-3"><button type="submit" disabled={!root.trim()} className={primaryClass}>{t('Migrate to new root')}</button><p className="text-xs text-[var(--muted-foreground)]">{t('Old folders are kept as a backup. Finish running conversations before migrating.')}</p></div>}
            </form>
          </SettingSection>
        </fieldset>
      )}
      {browsing && <ServerFolderPicker onClose={() => setBrowsing(false)} onSelect={folder => {
        setPath(folder.path)
        if (!name.trim()) setName(folder.name.slice(0, 100))
      }} />}
    </div>
  )
}
