'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'
import {
  createWorkspaceFolder,
  formatFileSize,
  getWorkspaceFileGrant,
  grantWorkspaceFiles,
  listWorkspaceFiles,
  listWorkspaceTrash,
  previewWorkspaceFile,
  renameWorkspaceEntry,
  restoreWorkspaceEntry,
  revokeWorkspaceFiles,
  trashWorkspaceEntry,
  uploadWorkspaceFile,
  WorkspaceUploadConflictError,
  type WorkspaceFileEntry,
  type WorkspaceFileGrant,
  type WorkspaceTrashBatch,
} from '@/lib/workspace-files-api'

/**
 * Admin-only browser for the files inside one registered workspace.
 *
 * Writes require an explicit, per-workspace grant: the first mutating action
 * opens the grant dialog, and the backend enforces the same rule (a missing
 * grant is a 403, not a server error). DeepTutor's own state — `.deeptutor/`,
 * SQLite files and `skills/` — is filtered out by the backend and cannot be
 * reached from here.
 *
 * Deletes are soft: entries move into the workspace trash and the panel keeps
 * a restore view, because a mis-click on a question bank must be reversible
 * without shell access.
 */
export interface WorkspaceFileManagerProps {
  workspaceId: string
  workspaceName: string
  open: boolean
  onClose: () => void
}

type View = 'files' | 'trash'

export function WorkspaceFileManager({
  workspaceId,
  workspaceName,
  open,
  onClose,
}: WorkspaceFileManagerProps) {
  const { t } = useTranslation()
  const [view, setView] = useState<View>('files')
  const [path, setPath] = useState('.')
  const [entries, setEntries] = useState<WorkspaceFileEntry[]>([])
  const [truncated, setTruncated] = useState(false)
  const [grant, setGrant] = useState<WorkspaceFileGrant | null>(null)
  const [trash, setTrash] = useState<WorkspaceTrashBatch[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [preview, setPreview] = useState<{ path: string; content: string } | null>(null)
  const [renaming, setRenaming] = useState<WorkspaceFileEntry | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [creatingFolder, setCreatingFolder] = useState(false)
  const [folderName, setFolderName] = useState('')
  const [confirmGrant, setConfirmGrant] = useState(false)
  // After the user accepts the grant dialog, re-run the action that was
  // blocked. Keeping it here means a first upload is not silently dropped.
  const pendingAction = useRef<(() => Promise<void>) | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const granted = grant?.granted === true

  const parentPath = useMemo(() => {
    if (path === '.' || !path.includes('/')) return '.'
    return path.slice(0, path.lastIndexOf('/'))
  }, [path])

  const refresh = useCallback(async () => {
    if (!open) return
    setLoading(true)
    setError(null)
    try {
      const [listing, grantState] = await Promise.all([
        listWorkspaceFiles(workspaceId, path),
        getWorkspaceFileGrant(workspaceId),
      ])
      setEntries(listing.entries)
      setTruncated(listing.truncated)
      setGrant(grantState)
      if (view === 'trash') {
        setTrash(await listWorkspaceTrash(workspaceId))
      }
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
    } finally {
      setLoading(false)
    }
  }, [open, workspaceId, path, view])

  useEffect(() => {
    if (!open) return
    setPath('.')
    setView('files')
    setPreview(null)
    setNotice(null)
  }, [open, workspaceId])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 4000)
    return () => window.clearTimeout(timer)
  }, [notice])

  const withGrant = async (action: () => Promise<void>) => {
    if (!granted) {
      pendingAction.current = action
      setConfirmGrant(true)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
    } finally {
      setBusy(false)
    }
  }

  const handleGrant = async () => {
    setConfirmGrant(false)
    setBusy(true)
    setError(null)
    const next = pendingAction.current
    pendingAction.current = null
    try {
      setGrant(await grantWorkspaceFiles(workspaceId))
      setNotice(t('File management enabled for this workspace.'))
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
      return
    } finally {
      setBusy(false)
    }
    // Run the blocked action directly: `withGrant` closed over the pre-grant
    // `granted` value, so calling it here would reopen the same dialog.
    if (next) {
      setBusy(true)
      try {
        await next()
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : String(exc))
      } finally {
        setBusy(false)
      }
    }
  }

  const cancelGrant = () => {
    pendingAction.current = null
    setConfirmGrant(false)
  }

  const handleRevoke = async () => {
    setBusy(true)
    setError(null)
    try {
      setGrant(await revokeWorkspaceFiles(workspaceId))
      setNotice(t('File management disabled for this workspace.'))
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
    } finally {
      setBusy(false)
    }
  }

  const handleUpload = async (input: HTMLInputElement) => {
    const files = Array.from(input.files ?? [])
    if (files.length === 0) return
    input.value = ''
    await withGrant(async () => {
      setNotice(null)
      const uploaded: string[] = []
      try {
        for (const file of files) {
          let saved: WorkspaceFileEntry
          try {
            saved = await uploadWorkspaceFile(workspaceId, path, file)
          } catch (exc) {
            if (!(exc instanceof WorkspaceUploadConflictError)) throw exc
            if (!window.confirm(t('Replace the existing file "{{name}}"?', { name: file.name }))) {
              continue
            }
            saved = await uploadWorkspaceFile(workspaceId, path, file, true)
            setPreview(current => current?.path === saved.path ? null : current)
          }
          uploaded.push(saved.name)
        }
      } finally {
        if (uploaded.length > 0) {
          setNotice(
            uploaded.length === 1
              ? t('Uploaded {{name}}.', { name: uploaded[0] })
              : t('Uploaded {{count}} files.', { count: uploaded.length })
          )
          await refresh()
        }
      }
    })
  }

  const handleCreateFolder = async () => {
    const name = folderName.trim()
    if (!name) return
    const target = path === '.' ? name : `${path}/${name}`
    // Close this dialog before running the action: an ungranted workspace
    // routes through `withGrant` to the grant dialog, and leaving this one open
    // would stack two modals. The action is remembered and re-run after the
    // grant is accepted, so the name is not lost.
    setCreatingFolder(false)
    await withGrant(async () => {
      await createWorkspaceFolder(workspaceId, target)
      setFolderName('')
      setNotice(t('Created {{name}}.', { name }))
      await refresh()
    })
  }

  const handleRename = async () => {
    if (!renaming) return
    const name = renameValue.trim()
    if (!name || name === renaming.name) {
      setRenaming(null)
      return
    }
    // Close first, same reason as the folder dialog: an ungranted workspace
    // opens the grant modal and two stacked dialogs are unreachable.
    const target = renaming.path
    setRenaming(null)
    await withGrant(async () => {
      await renameWorkspaceEntry(workspaceId, target, name)
      setNotice(t('Renamed to {{name}}.', { name }))
      await refresh()
    })
  }

  const handleTrash = async (entry: WorkspaceFileEntry) => {
    await withGrant(async () => {
      await trashWorkspaceEntry(workspaceId, entry.path)
      setNotice(t('{{name}} moved to trash.', { name: entry.name }))
      await refresh()
    })
  }

  const handleRestore = async (
    batch: WorkspaceTrashBatch,
    item: WorkspaceTrashBatch['items'][number]
  ) => {
    await withGrant(async () => {
      // Empty destination restores to the exact folder it was deleted from,
      // recreating parents that the same delete took with it. The slot
      // identifies the delete operation, so a folder comes back whole.
      await restoreWorkspaceEntry(workspaceId, batch.batch, item.slot)
      setNotice(t('Restored {{name}}.', { name: item.original }))
      await refresh()
    })
  }

  const handlePreview = async (entry: WorkspaceFileEntry) => {
    setError(null)
    try {
      const payload = await previewWorkspaceFile(workspaceId, entry.path)
      setPreview({ path: entry.path, content: payload.content })
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
    }
  }

  const breadcrumb = useMemo(() => {
    const parts = path === '.' ? [] : path.split('/')
    return [{ label: workspaceName, target: '.' }].concat(
      parts.map((part, index) => ({
        label: part,
        target: parts.slice(0, index + 1).join('/'),
      }))
    )
  }, [path, workspaceName])

  return (
    <>
      <Dialog
        open={open}
        title={t('Manage files')}
        description={t(
          'Files inside {{name}}. System folders and databases are hidden and cannot be changed here.',
          { name: workspaceName }
        )}
        onClose={onClose}
        size="xl"
        busy={busy}
        closeOnEscape={!confirmGrant}
        closeLabel={t('Close')}
        closeTooltip={false}
        footer={
          <div className="flex items-center justify-between gap-2">
            <div className="text-xs text-[var(--muted-foreground)]">
              {granted
                ? t('File management enabled')
                : t('Read-only: grant access to make changes')}
            </div>
            <div className="flex items-center gap-2">
              {granted && (
                <Button variant="ghost" size="sm" onClick={handleRevoke} disabled={busy}>
                  {t('Revoke access')}
                </Button>
              )}
              <Button variant="secondary" size="sm" onClick={onClose}>
                {t('Close')}
              </Button>
            </div>
          </div>
        }
      >
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1 text-sm">
              {breadcrumb.map((crumb, index) => (
                <span key={crumb.target} className="flex items-center gap-1">
                  {index > 0 && <span className="text-[var(--muted-foreground)]">/</span>}
                  <button
                    type="button"
                    className="rounded px-1 hover:underline"
                    onClick={() => {
                      setPath(crumb.target)
                      setPreview(null)
                    }}
                  >
                    {crumb.label}
                  </button>
                </span>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                className={`rounded px-2 py-1 text-xs ${
                  view === 'files' ? 'bg-[var(--secondary)]' : ''
                }`}
                onClick={() => setView('files')}
              >
                {t('Files')}
              </button>
              <button
                type="button"
                className={`rounded px-2 py-1 text-xs ${
                  view === 'trash' ? 'bg-[var(--secondary)]' : ''
                }`}
                onClick={() => {
                  setView('trash')
                  void listWorkspaceTrash(workspaceId)
                    .then(setTrash)
                    .catch(() => setTrash([]))
                }}
              >
                {t('Trash')}
              </button>
            </div>
          </div>

          {error && (
            <div className="rounded bg-[var(--destructive)]/10 px-3 py-2 text-sm text-[var(--destructive)]">
              {error}
            </div>
          )}
          {notice && (
            <div className="rounded bg-[var(--secondary)] px-3 py-2 text-sm">{notice}</div>
          )}

          {view === 'files' && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                {path !== '.' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setPath(parentPath)
                      setPreview(null)
                    }}
                  >
                    {t('Up one level')}
                  </Button>
                )}
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setCreatingFolder(true)}
                  disabled={busy}
                >
                  {t('New folder')}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy}
                >
                  {t('Upload files')}
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  className="hidden"
                  onChange={event => void handleUpload(event.currentTarget)}
                />
              </div>

              {loading ? (
                <div className="py-8 text-center text-sm text-[var(--muted-foreground)]">
                  {t('Loading…')}
                </div>
              ) : entries.length === 0 ? (
                <div className="py-8 text-center text-sm text-[var(--muted-foreground)]">
                  {t('This folder is empty')}
                </div>
              ) : (
                <ul className="divide-y rounded border">
                  {entries.map(entry => (
                    <li
                      key={entry.path}
                      className="flex items-center justify-between gap-2 px-3 py-2 text-sm"
                    >
                      <button
                        type="button"
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                        onClick={() => {
                          if (entry.kind === 'directory') {
                            setPath(entry.path)
                            setPreview(null)
                          } else if (/\.(md|txt)$/i.test(entry.name)) {
                            void handlePreview(entry)
                          }
                        }}
                      >
                        <span aria-hidden>{entry.kind === 'directory' ? '📁' : '📄'}</span>
                        <span className="truncate">{entry.name}</span>
                        <span className="shrink-0 text-xs text-[var(--muted-foreground)]">
                          {entry.kind === 'file' ? formatFileSize(entry.size_bytes) : ''}
                        </span>
                      </button>
                      <div className="flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          className="rounded px-2 py-1 text-xs hover:bg-[var(--secondary)]"
                          onClick={() => {
                            setRenaming(entry)
                            setRenameValue(entry.name)
                          }}
                        >
                          {t('Rename')}
                        </button>
                        <button
                          type="button"
                          className="rounded px-2 py-1 text-xs text-[var(--destructive)] hover:bg-[var(--destructive)]/10"
                          onClick={() => void handleTrash(entry)}
                        >
                          {t('Delete')}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {truncated && (
                <div className="text-xs text-[var(--muted-foreground)]">
                  {t('Too many entries; showing the first 1000.')}
                </div>
              )}
            </>
          )}

          {view === 'trash' && (
            <div className="flex flex-col gap-2">
              {trash.length === 0 ? (
                <div className="py-8 text-center text-sm text-[var(--muted-foreground)]">
                  {t('Trash is empty')}
                </div>
              ) : (
                trash.map(batch => (
                  <div key={batch.batch} className="rounded border p-2">
                    <div className="mb-1 text-xs text-[var(--muted-foreground)]">{batch.batch}</div>
                    <ul className="divide-y">
                      {batch.items.map(item => (
                        <li
                          key={`${batch.batch}:${item.slot}`}
                          className="flex items-center justify-between gap-2 py-1 text-sm"
                        >
                          <span className="truncate">{item.original}</span>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleRestore(batch, item)}
                            disabled={busy}
                          >
                            {t('Restore')}
                          </Button>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))
              )}
            </div>
          )}

          {preview && (
            <div className="rounded border">
              <div className="flex items-center justify-between border-b px-3 py-1 text-xs">
                <span className="truncate">{preview.path}</span>
                <button type="button" className="hover:underline" onClick={() => setPreview(null)}>
                  {t('Close preview')}
                </button>
              </div>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap p-3 text-xs">
                {preview.content}
              </pre>
            </div>
          )}
        </div>
      </Dialog>

      <Dialog
        open={confirmGrant}
        title={t('Enable file management')}
        description={t(
          'Allow creating, uploading, renaming and deleting files in {{name}}. DeepTutor system folders and databases are unaffected.',
          { name: workspaceName }
        )}
        onClose={cancelGrant}
        size="sm"
        closeLabel={t('Close')}
        closeTooltip={false}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={cancelGrant}>
              {t('Cancel')}
            </Button>
            <Button size="sm" onClick={handleGrant} disabled={busy}>
              {t('Enable')}
            </Button>
          </div>
        }
      >
        <p className="text-sm text-[var(--muted-foreground)]">
          {t('Deleted files go to trash first and can be restored at any time.')}
        </p>
      </Dialog>

      <Dialog
        open={creatingFolder}
        title={t('New folder')}
        onClose={() => setCreatingFolder(false)}
        size="sm"
        closeLabel={t('Close')}
        closeTooltip={false}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setCreatingFolder(false)}>
              {t('Cancel')}
            </Button>
            <Button size="sm" onClick={handleCreateFolder} disabled={busy || !folderName.trim()}>
              {t('Create')}
            </Button>
          </div>
        }
      >
        <input
          className="w-full rounded border px-2 py-1 text-sm"
          value={folderName}
          autoFocus
          onChange={event => setFolderName(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && folderName.trim() && !busy) {
              event.preventDefault()
              void handleCreateFolder()
            }
          }}
          placeholder={t('Folder name')}
        />
      </Dialog>

      <Dialog
        open={renaming !== null}
        title={t('Rename')}
        onClose={() => setRenaming(null)}
        size="sm"
        closeLabel={t('Close')}
        closeTooltip={false}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setRenaming(null)}>
              {t('Cancel')}
            </Button>
            <Button size="sm" onClick={handleRename} disabled={busy || !renameValue.trim()}>
              {t('Save')}
            </Button>
          </div>
        }
      >
        <input
          className="w-full rounded border px-2 py-1 text-sm"
          value={renameValue}
          autoFocus
          onChange={event => setRenameValue(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && renameValue.trim() && !busy) {
              event.preventDefault()
              void handleRename()
            }
          }}
        />
      </Dialog>
    </>
  )
}

export default WorkspaceFileManager
