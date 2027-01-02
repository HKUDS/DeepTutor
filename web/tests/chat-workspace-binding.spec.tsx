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
  archiveWorkspace: vi.fn(),
  settingsAccess: { resolved: false, hideAdminOnly: true, showLearnerOnly: false, showGuardianOnly: false, showDataMigration: false },
  browse: vi.fn(),
}))
vi.mock('@/lib/workspace-scope', () => ({
  onWorkspaceArchived: fixtures.archiveWorkspace,
  selectWorkspace: fixtures.navigateWorkspace,
  activeWorkspaceId: () => new URLSearchParams(window.location.search).get('dt_workspace') ?? '',
}))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ enabled: false, isAdmin: true, statusAvailable: true }) }))
vi.mock('@/features/settings/navigation/SettingsAccessProvider', () => ({ useSettingsAccess: () => fixtures.settingsAccess }))
vi.mock('@/features/chat/ChatStateAdapter', () => ({
  useChatStateAdapter: () => ({ state: fixtures.state, configureSession: fixtures.configure }),
}))
vi.mock('@/lib/chat-consult', () => ({
  getChatConsult: async () => ({
    agents: { 'account:kb:code': 'Code' }, partners: { p: 'Coach' }, bounds: [1, 12],
  }),
}))
vi.mock('@/lib/personas-api', () => ({ listPersonas: async () => [{ name: 'teacher' }] }))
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
const adminCapabilities = { manage_storage: true, manage_files: true, manage_resources: true, manage_workspaces: true }
const userCapabilities = { ...adminCapabilities, manage_storage: false, manage_files: false }
function BindingHarness() {
  const binding = useWorkspaceBinding(fixtures.state, fixtures.configure)
  return <WorkspacePill workspaces={[workspace]} workspaceId={fixtures.state.workspaceId || ''} onSelect={binding.selectWorkspace} error={binding.error} disabled={fixtures.state.isStreaming || binding.pending} />
}
async function openPicker() { await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Conversation workspace' })) }) }
async function pickAlgebra() { await openPicker(); fireEvent.click(screen.getByRole('menuitemradio', { name: 'Algebra' })) }
beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/chat')
  fixtures.state = { sessionKey: 'draft-a', sessionId: null, workspaceId: null, isStreaming: false }
  fixtures.settingsAccess = { resolved: false, hideAdminOnly: true, showLearnerOnly: false, showGuardianOnly: false, showDataMigration: false }
  fixtures.list.mockResolvedValue([workspace])
  fixtures.catalog.mockResolvedValue({ root: '/root', workspaces: [workspace], capabilities: adminCapabilities })
  fixtures.migrate.mockResolvedValue({ root: '/new-root', workspaces: [workspace] })
  fixtures.save.mockResolvedValue(workspace)
  fixtures.move.mockResolvedValue({})
})
afterEach(cleanup)

it('saves explicit no agent independently from persona and budget', async () => {
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'workspaceDefaults.title' }))
  const persona = await screen.findByRole('combobox', { name: 'Persona' })
  const target = screen.getByRole('combobox', { name: 'consult.target' })
  expect(target).toHaveValue('')
  fireEvent.change(persona, { target: { value: 'teacher' } })
  fireEvent.change(target, { target: { value: 'none' } })
  fireEvent.change(screen.getByRole('combobox', { name: 'Max rounds DeepTutor may ask' }), { target: { value: '4' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({
    chat_defaults: { persona: 'teacher', consult: {}, subagent_consult_budget: 4 },
  }, 'ws_a'))
})

it('can restore inheritance and never offers an agent excluded by workspace resources', async () => {
  fixtures.catalog.mockResolvedValue({ root: '/root', workspaces: [{
    ...workspace,
    resources: { skills: null, mcp: null, knowledge_bases: [] },
    chat_defaults: { consult: { consult_partner_id: 'p' } },
  }] })
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'workspaceDefaults.title' }))
  const target = await screen.findByRole('combobox', { name: 'consult.target' })
  expect(target).toHaveValue('partner:p')
  expect(screen.queryByRole('option', { name: 'Code' })).toBeNull()
  fireEvent.change(target, { target: { value: '' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ chat_defaults: {} }, 'ws_a'))
})

it('selects an existing server directory without renaming or rewriting its resources', async () => {
  fixtures.browse.mockResolvedValue({ roots: [{ name: 'materials', path: '/materials' }],
    path: workspace.path, name: 'algebra', parent: '/materials', folders: [], truncated: false })
  render(<BindingHarness />)
  await openPicker()
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Choose a server folder' }))
  await screen.findByText('No subfolders')
  fireEvent.click(screen.getByRole('button', { name: 'Select this folder' }))
  await waitFor(() => expect(fixtures.navigateWorkspace).toHaveBeenCalledWith('ws_a', '/chat', expect.anything()))
  expect(fixtures.save).not.toHaveBeenCalled()
})

it('binds a draft and preserves omitted versus explicit null on the wire', async () => {
  render(<BindingHarness />)
  await pickAlgebra()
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
  await openPicker()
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
  await pickAlgebra()
  fixtures.state = { ...fixtures.state, sessionKey: 'draft-b', sessionId: 'other' }
  await act(async () => resolve())
  expect(fixtures.configure).toHaveBeenCalledWith({ workspaceId: 'ws_a' }, 'draft-a')
})
it('keeps ownership on failure and disables moving a running turn', async () => {
  fixtures.state.sessionId = 'existing'
  fixtures.move.mockRejectedValue(new Error('Turn is running'))
  const { rerender } = render(<BindingHarness />)
  await pickAlgebra()
  expect(await screen.findByRole('alert')).toHaveTextContent('Turn is running')
  expect(fixtures.configure).not.toHaveBeenCalled()
  fixtures.state.isStreaming = true
  rerender(<BindingHarness />)
  expect(screen.getByRole('button', { name: 'Conversation workspace' })).toBeDisabled()
})
it('creates managed folders and registers existing folders from settings', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('/materials/algebra')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'New workspace' })) })
  fireEvent.change(screen.getByPlaceholderText('e.g. Probability'), {
    target: { value: 'Geometry' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ name: 'Geometry', resources: { skills: null, mcp: null, knowledge_bases: null } }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Create workspace' })).toBeNull())
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'New workspace' })) })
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

it('does not offer to create a saved workspace again when only the reload fails', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('/materials/algebra')
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'New workspace' })) })
  fireEvent.change(screen.getByPlaceholderText('e.g. Probability'), { target: { value: 'Geometry' } })
  fixtures.catalog.mockRejectedValueOnce(new Error('offline'))
  fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('offline')
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Create workspace' })).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  expect(fixtures.save).toHaveBeenCalledOnce()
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

it('hides system, general, archived and invalid workspaces as new chat destinations', async () => {
  render(<WorkspacePill workspaces={[
    { ...workspace, workspace_id: 'system', display_name: 'System', kind: 'system' },
    { ...workspace, workspace_id: 'general', display_name: 'General', kind: 'general' },
    { ...workspace, workspace_id: 'archive', display_name: 'Archive', archived: true },
    { ...workspace, workspace_id: 'invalid', display_name: 'Invalid', status: 'invalid' },
    workspace,
  ]} workspaceId="ws_a" onSelect={fixtures.configure} />)
  await openPicker()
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
  await pickAlgebra()
  expect(screen.getByRole('button', { name: 'Conversation workspace' })).toBeDisabled()
  expect(fixtures.configure).not.toHaveBeenCalled()
  await act(async () => resolve())
  expect(fixtures.configure).toHaveBeenCalledOnce()
})

it('renames a workspace through its row actions', async () => {
  render(<WorkspaceSettingsSection />)
  await screen.findByText('Algebra')
  fireEvent.click(screen.getByRole('button', { name: 'Rename workspace' }))
  fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Geometry' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ name: 'Geometry' }, 'ws_a'))
  await waitFor(() => expect(screen.queryByLabelText('Workspace name')).toBeNull())
})

it('moves archived workspaces into a collapsed section and restores them to the active list', async () => {
  const geometry: ChatWorkspaceRegistration = { ...workspace, workspace_id: 'ws_b', display_name: 'Geometry', path: '/materials/geometry' }
  let workspaces: ChatWorkspaceRegistration[] = [
    workspace,
    geometry,
    { ...workspace, workspace_id: 'general', kind: 'general', path: '/root/general' },
    { ...workspace, workspace_id: 'system', kind: 'system', path: '/root/system' },
  ]
  fixtures.catalog.mockImplementation(async () => ({ root: '/root', workspaces, capabilities: adminCapabilities }))
  fixtures.save.mockImplementation(async (input: { archived: boolean }, workspaceId: string) => {
    workspaces = workspaces.map(row => row.workspace_id === workspaceId ? { ...row, archived: input.archived } : row)
    return workspaces.find(row => row.workspace_id === workspaceId)
  })

  render(<WorkspaceSettingsSection />)
  const algebraRow = await screen.findByRole('article', { name: 'Algebra' })
  const activeSection = screen.getByRole('heading', { name: 'Custom workspaces' }).closest('section')!
  expect(activeSection).toContainElement(algebraRow)
  expect(screen.queryByRole('button', { name: /^Archived workspaces/ })).toBeNull()

  fireEvent.click(within(algebraRow).getByRole('button', { name: 'Archive workspace' }))
  const archiveToggle = await screen.findByRole('button', { name: 'Archived workspaces (1)' })
  expect(fixtures.save).toHaveBeenCalledWith({ archived: true }, 'ws_a')
  expect(fixtures.archiveWorkspace).toHaveBeenCalledWith('ws_a')
  expect(archiveToggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('article', { name: 'Algebra' })).toBeNull()
  expect(within(activeSection).getByRole('article', { name: 'Geometry' })).toBeInTheDocument()

  fireEvent.click(archiveToggle)
  expect(archiveToggle).toHaveAttribute('aria-expanded', 'true')
  const archiveSection = archiveToggle.closest('section')!
  const archivedAlgebra = within(archiveSection).getByRole('article', { name: 'Algebra' })
  expect(archivedAlgebra).toHaveTextContent('/materials/algebra')
  expect(within(archivedAlgebra).getAllByRole('button')).toEqual([
    within(archivedAlgebra).getByRole('button', { name: 'Restore workspace' }),
    within(archivedAlgebra).getByRole('button', { name: 'Remove workspace' }),
  ])
  expect(within(archivedAlgebra).queryByRole('link')).toBeNull()
  expect(within(activeSection).queryByRole('article', { name: 'Algebra' })).toBeNull()
  fireEvent.click(archiveToggle)
  expect(screen.queryByRole('article', { name: 'Algebra' })).toBeNull()

  fireEvent.click(within(activeSection).getByRole('button', { name: 'Archive workspace' }))
  const allArchivedToggle = await screen.findByRole('button', { name: 'Archived workspaces (2)' })
  expect(fixtures.save).toHaveBeenCalledWith({ archived: true }, 'ws_b')
  expect(within(activeSection).getByText('No active workspaces.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'New workspace' })).toBeEnabled()
  expect(screen.getByRole('article', { name: 'Default workspace' })).toBeVisible()
  expect(screen.getByRole('article', { name: 'System workspace' })).toBeVisible()

  fireEvent.click(allArchivedToggle)
  fireEvent.click(within(screen.getByRole('article', { name: 'Algebra' })).getByRole('button', { name: 'Restore workspace' }))
  await waitFor(() => expect(within(activeSection).getByRole('article', { name: 'Algebra' })).toBeVisible())
  expect(fixtures.save).toHaveBeenCalledWith({ archived: false }, 'ws_a')
  expect(screen.getByRole('button', { name: 'Archived workspaces (1)' })).toHaveAttribute('aria-expanded', 'true')
  expect(within(archiveSection).queryByRole('article', { name: 'Algebra' })).toBeNull()
  expect(within(activeSection).getByText('/materials/algebra')).toBeVisible()
  expect(within(activeSection).getByRole('button', { name: 'Archive workspace' })).toBeEnabled()

  const archivedGeometry = within(archiveSection).getByRole('article', { name: 'Geometry' })
  expect(archivedGeometry).toHaveTextContent('/materials/geometry')
  fireEvent.click(within(archivedGeometry).getByRole('button', { name: 'Restore workspace' }))
  await waitFor(() => expect(within(activeSection).getByRole('article', { name: 'Geometry' })).toBeVisible())
  expect(fixtures.save).toHaveBeenCalledWith({ archived: false }, 'ws_b')
  expect(fixtures.archiveWorkspace.mock.calls).toEqual([['ws_a'], ['ws_b']])
  expect(screen.queryByRole('button', { name: /^Archived workspaces/ })).toBeNull()
})

it('keeps personal workspace actions while hiding the server storage surface', async () => {
  fixtures.catalog.mockResolvedValue({ root: '/root', capabilities: userCapabilities, workspaces: [
    workspace,
    { ...workspace, workspace_id: 'archive', display_name: 'Archived', path: '/private/archive', archived: true },
    { ...workspace, workspace_id: 'general', kind: 'general', path: '/private/general' },
    { ...workspace, workspace_id: 'system', kind: 'system', path: '/private/system' },
  ] })
  render(<WorkspaceSettingsSection />)
  await screen.findByRole('article', { name: 'Algebra' })
  expect(screen.queryByText('/materials/algebra')).toBeNull()
  expect(screen.queryByRole('article', { name: 'System workspace' })).toBeNull()
  expect(screen.queryByRole('heading', { name: 'Storage location' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Manage files' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Move folder' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Rename workspace' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Archive workspace' })).toBeEnabled()
  expect(screen.getAllByRole('button', { name: 'Assigned resources' }).length).toBeGreaterThan(0)
  fireEvent.click(screen.getByRole('button', { name: 'Archived workspaces (1)' }))
  expect(screen.queryByText('/private/archive')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Remove workspace' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Restore workspace' })).toBeEnabled()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'New workspace' })) })
  expect(screen.queryByLabelText('Existing folder path (optional)')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Choose a server folder' })).toBeNull()
  expect(screen.getByRole('textbox', { name: 'Workspace instructions' })).toBeVisible()
})

it('omits resource assignments from creation when the account cannot manage resources', async () => {
  fixtures.catalog.mockResolvedValue({ root: '/root', capabilities: { ...userCapabilities, manage_resources: false }, workspaces: [workspace] })
  render(<WorkspaceSettingsSection />)
  await screen.findByRole('article', { name: 'Algebra' })
  expect(screen.queryByRole('button', { name: 'Assigned resources' })).toBeNull()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'New workspace' })) })
  fireEvent.change(screen.getByPlaceholderText('e.g. Probability'), { target: { value: 'Physics' } })
  expect(screen.queryByRole('combobox')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
  await waitFor(() => expect(fixtures.save).toHaveBeenCalledWith({ name: 'Physics' }))
})

it('respects denied workspace management permissions', async () => {
  fixtures.catalog.mockResolvedValue({ root: '', capabilities: { ...userCapabilities, manage_resources: false, manage_workspaces: false }, workspaces: [workspace] })
  render(<WorkspaceSettingsSection />)
  await screen.findByRole('article', { name: 'Algebra' })
  expect(screen.queryByRole('button', { name: 'New workspace' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Rename workspace' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Archive workspace' })).toBeNull()
  expect(screen.queryByRole('link', { name: 'New chat' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Workspace instructions' })).toBeNull()
})

it('hides legacy server management options until settings access resolves', async () => {
  fixtures.catalog.mockResolvedValue({ root: '/root', workspaces: [workspace] })
  const { rerender } = render(<WorkspaceSettingsSection />)
  await screen.findByRole('article', { name: 'Algebra' })
  expect(screen.queryByText('/materials/algebra')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Move folder' })).toBeNull()
  fixtures.settingsAccess = { ...fixtures.settingsAccess, resolved: true, hideAdminOnly: false }
  rerender(<WorkspaceSettingsSection />)
  expect(screen.getByText('/materials/algebra')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Move folder' })).toBeEnabled()
})

it('hides the server folder shortcut until authorized by the workspace catalog', async () => {
  fixtures.catalog.mockResolvedValue({ root: '', workspaces: [workspace], capabilities: userCapabilities })
  render(<BindingHarness />)
  await openPicker()
  expect(screen.queryByRole('menuitem', { name: 'Choose a server folder' })).toBeNull()
  await screen.findByRole('button', { name: 'New workspace' })
  expect(screen.queryByRole('menuitem', { name: 'Choose a server folder' })).toBeNull()
  expect(screen.getByRole('menuitemradio', { name: 'Algebra' })).toBeEnabled()
})

it('keeps a pending root destination when a workspace is renamed', async () => {
  render(<WorkspaceSettingsSection />)
  const root = await screen.findByLabelText('Workspace root folder')
  fireEvent.change(root, { target: { value: '/pending' } })
  fireEvent.click(screen.getByRole('button', { name: 'Rename workspace' }))
  fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Geometry' } })
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', workspaces: [{ ...workspace, display_name: 'Geometry' }], capabilities: adminCapabilities })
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

  fixtures.catalog.mockResolvedValueOnce({ root: '/new-root', workspaces: [workspace], capabilities: adminCapabilities })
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
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', capabilities: adminCapabilities, workspaces: [archived] })
  const preview = { display_name: 'Algebra', path: '/materials/algebra', conversations: 3, files: 12 }
  fixtures.preview.mockResolvedValue(preview)
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Archived workspaces (1)' }))
  const button = await screen.findByRole('button', { name: 'Remove workspace' })
  fireEvent.click(button)
  const dialog = within(await screen.findByRole('alertdialog'))
  expect(fixtures.preview).toHaveBeenCalledWith('ws_a')
  for (const text of ['Algebra', '/materials/algebra', '3', '12']) expect(dialog.getByText(text)).toBeVisible()
  expect(dialog.getByText(/stay on disk.*History or Archive/)).toBeVisible()
  fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }))
  expect(fixtures.remove).not.toHaveBeenCalled()
  fireEvent.click(button)
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', capabilities: adminCapabilities, workspaces: [] })
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(screen.queryByText('Algebra')).toBeNull())
  expect(fixtures.remove).toHaveBeenCalledWith('ws_a', preview)
})

it('hides removal for active, unarchived and built-in workspaces', async () => {
  window.history.replaceState(null, '', '/settings?dt_workspace=ws_a')
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', capabilities: adminCapabilities, workspaces: [
    { ...workspace, archived: true },
    { ...workspace, workspace_id: 'ws_b', display_name: 'Course' },
    { ...workspace, workspace_id: 'ws_general', kind: 'general', archived: true },
  ] })
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Archived workspaces (1)' }))
  await screen.findByText('Course')
  expect(screen.queryByRole('button', { name: 'Remove workspace' })).toBeNull()
})

it('keeps the workspace registered when the removal preview fails', async () => {
  fixtures.catalog.mockResolvedValueOnce({ root: '/root', capabilities: adminCapabilities, workspaces: [{ ...workspace, archived: true }] })
  fixtures.preview.mockRejectedValueOnce(new Error('Workspace data is busy'))
  render(<WorkspaceSettingsSection />)
  fireEvent.click(await screen.findByRole('button', { name: 'Archived workspaces (1)' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Remove workspace' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Workspace data is busy')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(fixtures.remove).not.toHaveBeenCalled()
})
