import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WorkspacePill } from '@/components/workspaces/WorkspacePill'
import { useWorkspaceBinding } from '@/hooks/useWorkspaceBinding'
import type { ChatWorkspaceRegistration } from '@/lib/workspaces-api'
import WorkspaceSettingsSection from '@/features/settings/sections/WorkspaceSettingsSection'
import { buildStartTurnInput } from '@/features/chat/controllers/buildStartTurnInput'

const fixtures = vi.hoisted(() => ({
  state: {
    sessionKey: 'draft-a',
    sessionId: null as string | null,
    workspaceId: null as string | null,
    isStreaming: false,
  },
  configure: vi.fn(),
  list: vi.fn(),
  save: vi.fn(),
  preview: vi.fn(),
  remove: vi.fn(),
  move: vi.fn(),
  catalog: vi.fn(),
  migrate: vi.fn(),
  snapshot: vi.fn(),
  navigateWorkspace: vi.fn(),
  browse: vi.fn(),
}))
vi.mock('@/lib/workspace-scope', () => ({
  selectWorkspace: fixtures.navigateWorkspace,
  activeWorkspaceId: () => new URLSearchParams(window.location.search).get('dt_workspace') ?? '',
}))
vi.mock('@/features/chat/ChatStateAdapter', () => ({
  useChatStateAdapter: () => ({ state: fixtures.state, configureSession: fixtures.configure }),
}))
vi.mock('@/lib/workspaces-api', () => ({
  browseServerFolders: fixtures.browse,
  inheritedWorkspaceResources: () => ({ skills: null, mcp: null, knowledge_bases: null }),
  getWorkspaceResources: async () => ({ skills: [], mcp: [], knowledge_bases: [] }),
  listWorkspaces: fixtures.list,
  getWorkspaceCatalog: fixtures.catalog,
  migrateWorkspace: fixtures.migrate,
  getSystemWorkspaceSnapshot: fixtures.snapshot,
  workspaceLabel: (row: { display_name: string }) => row.display_name,
  saveWorkspace: fixtures.save,
  previewWorkspaceRemoval: fixtures.preview,
  removeWorkspace: fixtures.remove,
  workspaceChatHref: (id: string) => `/chat?workspace=${id}`,
}))
vi.mock('@/lib/session-api', () => ({ updateSessionOrganization: fixtures.move }))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))
const workspace: ChatWorkspaceRegistration = {
  workspace_id: 'ws_a',
  kind: 'workspace',
  follows_root: true,
  display_name: 'Algebra',
  path: '/materials/algebra',
  archived: false,
  status: 'ready',
  error: '',
  created_at: '',
}
function BindingHarness() {
  const binding = useWorkspaceBinding(fixtures.state, fixtures.configure)
  return <WorkspacePill workspaces={[workspace]} workspaceId={fixtures.state.workspaceId || ''} onSelect={binding.selectWorkspace} error={binding.error} disabled={fixtures.state.isStreaming || binding.pending} />
}
function openPicker() { fireEvent.click(screen.getByRole('button', { name: 'Conversation workspace' })) }
function pickAlgebra() { openPicker(); fireEvent.click(screen.getByRole('menuitemradio', { name: 'Algebra' })) }
beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/chat')
  fixtures.state = { sessionKey: 'draft-a', sessionId: null, workspaceId: null, isStreaming: false }
  fixtures.list.mockResolvedValue([workspace])
  fixtures.catalog.mockResolvedValue({ root: '/root', workspaces: [workspace] })
  fixtures.migrate.mockResolvedValue({ root: '/new-root', workspaces: [workspace] })
  fixtures.save.mockResolvedValue(workspace)
  fixtures.move.mockResolvedValue({})
})
afterEach(cleanup)

it('selects an existing server directory without renaming or rewriting its resources', async () => {
  fixtures.browse.mockResolvedValue({ roots: [{ name: 'materials', path: '/materials' }],
    path: workspace.path, name: 'algebra', parent: '/materials', folders: [], truncated: false })
  render(<BindingHarness />)
  openPicker()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Choose a server folder' }))
  await screen.findByText('No subfolders')
  fireEvent.click(screen.getByRole('button', { name: 'Select this folder' }))
  await waitFor(() => expect(fixtures.navigateWorkspace).toHaveBeenCalledWith('ws_a', '/chat', expect.anything()))
  expect(fixtures.save).not.toHaveBeenCalled()
})

it('binds a draft and preserves omitted versus explicit null on the wire', async () => {
  render(<BindingHarness />)
  pickAlgebra()
  expect(fixtures.configure).not.toHaveBeenCalled()
  expect(fixtures.move).not.toHaveBeenCalled()
  expect(fixtures.navigateWorkspace).toHaveBeenCalledWith('ws_a', '/chat', expect.objectContaining({ beforeNavigate: expect.any(Function) }))
  expect(buildStartTurnInput({ content: 'hello', workspaceId: 'ws_a' }).workspace_id).toBe('ws_a')
  expect(buildStartTurnInput({ content: 'hello', workspaceId: null }).workspace_id).toBeNull()
  expect(buildStartTurnInput({ content: 'continue', sessionId: 'existing' })).not.toHaveProperty(
    'workspace_id'
  )
})
it('persists a move before updating the existing session UI', async () => {
  fixtures.state.sessionId = 'existing'
  fixtures.state.workspaceId = 'ws_a'
  render(<BindingHarness />)
  openPicker()
  fireEvent.click(screen.getByRole('button', { name: 'Default workspace' }))
  await waitFor(() =>
    expect(fixtures.configure).toHaveBeenCalledWith({ workspaceId: null }, 'draft-a')
  )
  expect(fixtures.move).toHaveBeenCalledWith('existing', { workspace_id: null })
})
it('keeps the source session key if the user switches while a move is pending', async () => {
  fixtures.state.sessionId = 'existing'
  let resolve!: () => void
  fixtures.move.mockReturnValue(
    new Promise<void>(done => {
      resolve = done
    })
  )
  render(<BindingHarness />)
  pickAlgebra()
  fixtures.state = { ...fixtures.state, sessionKey: 'draft-b', sessionId: 'other' }
  await act(async () => resolve())
  expect(fixtures.configure).toHaveBeenCalledWith({ workspaceId: 'ws_a' }, 'draft-a')
})
it('keeps ownership on failure and disables moving a running turn', async () => {
  fixtures.state.sessionId = 'existing'
  fixtures.move.mockRejectedValue(new Error('Turn is running'))
  const { rerender } = render(<BindingHarness />)
  pickAlgebra()
  expect(await screen.findByRole('alert')).toHaveTextContent('Turn is running')
  expect(fixtures.configure).not.toHaveBeenCalled()
  fixtures.state.isStreaming = true
  rerender(<BindingHarness />)
  expect(screen.getByRole('button', { name: 'Conversation workspace' })).toBeDisabled()
})
it('creates managed folders and registers existing folders from settings', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('/materials/algebra')
  fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))
  fireEvent.change(screen.getByPlaceholderText('e.g. Probability'), {
    target: { value: 'Geometry' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ name: 'Geometry', resources: { skills: null, mcp: null, knowledge_bases: null } }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Create workspace' })).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'New workspace' }))
  fireEvent.change(screen.getByPlaceholderText('e.g. Probability'), {
    target: { value: 'Research' },
  })
  fireEvent.change(screen.getByPlaceholderText('Leave empty to create under root'), {
    target: { value: '/my/research' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
  await waitFor(() =>
    expect(fixtures.save).toHaveBeenCalledWith({ name: 'Research', path: '/my/research', resources: { skills: null, mcp: null, knowledge_bases: null } })
  )
})

it('migrates the root through the explicit location action', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('/materials/algebra')
  fireEvent.change(screen.getByLabelText('Workspace root folder'), {
    target: { value: '/new-root' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Migrate to new root' }))
  await waitFor(() => expect(fixtures.migrate).toHaveBeenCalledWith('/new-root'))
})

it('hides system, general, archived and invalid workspaces as new chat destinations', () => {
  render(<WorkspacePill workspaces={[
    { ...workspace, workspace_id: 'system', display_name: 'System', kind: 'system' },
    { ...workspace, workspace_id: 'general', display_name: 'General', kind: 'general' },
    { ...workspace, workspace_id: 'archive', display_name: 'Archive', archived: true },
    { ...workspace, workspace_id: 'invalid', display_name: 'Invalid', status: 'invalid' },
    workspace,
  ]} workspaceId="ws_a" onSelect={fixtures.configure} />)
  openPicker()
  expect(screen.getByRole('button', { name: 'Default workspace' })).toBeInTheDocument()
  expect(screen.getByRole('menuitemradio', { name: 'Invalid' })).toBeDisabled()
  expect(screen.queryByRole('menuitemradio', { name: 'System' })).toBeNull()
  expect(screen.queryByRole('menuitemradio', { name: 'General' })).toBeNull()
  expect(screen.queryByRole('menuitemradio', { name: 'Archive' })).toBeNull()
})

it('blocks duplicate moves while persistence is pending', async () => {
  fixtures.state.sessionId = 'existing'
  let resolve!: () => void
  fixtures.move.mockReturnValue(new Promise<void>(done => { resolve = done }))
  render(<BindingHarness />)
  pickAlgebra()
  expect(screen.getByRole('button', { name: 'Conversation workspace' })).toBeDisabled()
  expect(fixtures.configure).not.toHaveBeenCalled()
  await act(async () => resolve())
  expect(fixtures.configure).toHaveBeenCalledOnce()
})

it.each(['Workspace instructions', 'Assigned resources'])(
  'closes %s on archive and keeps it closed after restore',
  async editor => {
    render(<WorkspaceSettingsSection />)
    fireEvent.click(await screen.findByRole('button', { name: editor }))
    expect(await screen.findByRole('button', { name: 'Save' })).toBeEnabled()

    fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [{ ...workspace, archived: true }] })
    fireEvent.click(screen.getByRole('button', { name: 'Archive workspace' }))
    const restore = await screen.findByRole('button', { name: 'Restore workspace' })
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()

    fireEvent.click(restore)
    await screen.findByRole('button', { name: editor })
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  }
)

it('keeps draft instructions if archiving fails', async () => {
  fixtures.save.mockRejectedValueOnce(new Error('Archive failed'))
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Workspace instructions' }))
  const field = screen.getByRole('textbox', { name: 'Workspace instructions' })
  fireEvent.change(field, { target: { value: 'Use short examples' } })
  fireEvent.click(screen.getByRole('button', { name: 'Archive workspace' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Archive failed')
  expect(field).toHaveValue('Use short examples')
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
})

it('renames and archives a workspace through its row actions', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('Algebra')
  fireEvent.click(screen.getByRole('button', { name: 'Rename workspace' }))
  fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Geometry' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ name: 'Geometry' }, 'ws_a'))
  await waitFor(() => expect(screen.queryByLabelText('Workspace name')).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'Archive workspace' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ archived: true }, 'ws_a'))
})

it('keeps a pending root destination when a workspace is renamed', async () => {
  render(<WorkspaceSettingsSection />)
  const root = await screen.findByLabelText('Workspace root folder')
  fireEvent.change(root, { target: { value: '/pending' } })
  fireEvent.click(screen.getByRole('button', { name: 'Rename workspace' }))
  fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Geometry' } })
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [{ ...workspace, display_name: 'Geometry' }] })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Geometry')
  expect(root).toHaveValue('/pending')
  expect(screen.getByRole('button', { name: 'Migrate to new root' })).toBeEnabled()
  expect(fixtures.migrate).not.toHaveBeenCalled()
})

it('keeps a failed root destination for retry and shows the confirmed path after success', async () => {
  fixtures.migrate.mockRejectedValueOnce(new Error('Migration failed'))
  render(<WorkspaceSettingsSection />)
  const root = await screen.findByLabelText('Workspace root folder')
  fireEvent.change(root, { target: { value: '/new-root/' } })
  fireEvent.click(screen.getByRole('button', { name: 'Migrate to new root' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Migration failed')
  expect(root).toHaveValue('/new-root/')

  fixtures.catalog.mockResolvedValueOnce({ root: '/new-root', workspaces: [workspace] })
  fireEvent.click(screen.getByRole('button', { name: 'Migrate to new root' }))
  await waitFor(() => expect(root).toHaveValue('/new-root'))
  expect(screen.queryByRole('button', { name: 'Migrate to new root' })).toBeNull()
})

it('keeps a failed migration form open with its destination and error', async () => {
  fixtures.migrate.mockRejectedValue(new Error('Destination already exists'))
  render(<WorkspaceSettingsSection />)
  await screen.findByText('Algebra')
  fireEvent.click(screen.getByRole('button', { name: 'Move folder' }))
  fireEvent.change(screen.getByLabelText('New storage folder'), { target: { value: '/existing' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start migration' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Destination already exists')
  expect(screen.getByLabelText('New storage folder')).toHaveValue('/existing')
  expect(fixtures.migrate).toHaveBeenCalledWith('/existing', 'ws_a')
})


it('saves an explicit empty resource selection without changing other resource types', async () => {
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Assigned resources' }))
  fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'selected' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ resources: { skills: [], mcp: null, knowledge_bases: null } }, 'ws_a'))
})

it('previews archived workspace removal, cancels, then confirms and refreshes', async () => {
  const archived = { ...workspace, archived: true }
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [archived] })
  const preview = { display_name: 'Algebra', path: '/materials/algebra', conversations: 3, files: 12 }
  fixtures.preview.mockResolvedValue(preview)
  render(<WorkspaceSettingsSection />)
  const button = await screen.findByRole('button', { name: 'Remove workspace' })
  fireEvent.click(button)
  const dialog = within(await screen.findByRole('alertdialog'))
  expect(fixtures.preview).toHaveBeenCalledWith('ws_a')
  for (const text of ['Algebra', '/materials/algebra', '3', '12']) expect(dialog.getByText(text)).toBeVisible()
  expect(dialog.getByText(/stay on disk.*History or Archive/)).toBeVisible()
  fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }))
  expect(fixtures.remove).not.toHaveBeenCalled()
  fireEvent.click(button)
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [] })
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(screen.queryByText('Algebra')).toBeNull())
  expect(fixtures.remove).toHaveBeenCalledWith('ws_a', preview)
})

it('hides removal for active, unarchived and built-in workspaces', async () => {
  window.history.replaceState(null, '', '/settings?dt_workspace=ws_a')
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [
    { ...workspace, archived: true },
    { ...workspace, workspace_id: 'ws_b', display_name: 'Course' },
    { ...workspace, workspace_id: 'ws_general', kind: 'general', archived: true },
  ] })
  render(<WorkspaceSettingsSection />)
  await screen.findByText('Course')
  expect(screen.queryByRole('button', { name: 'Remove workspace' })).toBeNull()
})

it('keeps the workspace registered when the removal preview fails', async () => {
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [{ ...workspace, archived: true }] })
  fixtures.preview.mockRejectedValueOnce(new Error('Workspace data is busy'))
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Remove workspace' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Workspace data is busy')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fixtures.remove).not.toHaveBeenCalled()
})
