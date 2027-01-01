import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WorkspaceFileManager } from '@/components/workspaces/WorkspaceFileManager'
import { WorkspaceUploadConflictError } from '@/lib/workspace-files-api'

const api = vi.hoisted(() => ({
  grant: vi.fn(),
  getGrant: vi.fn(),
  list: vi.fn(),
  upload: vi.fn(),
}))

vi.mock('@/lib/workspace-files-api', async original => ({
  ...(await original<object>()),
  grantWorkspaceFiles: api.grant,
  getWorkspaceFileGrant: api.getGrant,
  listWorkspaceFiles: api.list,
  uploadWorkspaceFile: api.upload,
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { name?: string }) => key.replace('{{name}}', values?.name ?? ''),
  }),
}))

beforeEach(() => {
  vi.resetAllMocks()
  api.list.mockResolvedValue({ entries: [], truncated: false })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function renderManager() {
  const { container } = render(
    <WorkspaceFileManager workspaceId="ws_notes" workspaceName="Notes" open onClose={vi.fn()} />
  )
  return container.querySelector<HTMLInputElement>('input[type="file"]')!
}

it('uploads the selected file after the first grant even though the input was cleared', async () => {
  api.getGrant.mockResolvedValueOnce({ granted: false }).mockResolvedValue({ granted: true })
  api.grant.mockResolvedValue({ granted: true })
  const file = new File(['notes'], 'notes.md')
  api.upload.mockResolvedValue({ name: file.name })
  const input = renderManager()
  await screen.findByText('This folder is empty')

  // The browser can empty the same FileList object when the input is reset.
  const liveFiles = [file]
  Object.defineProperty(input, 'files', { get: () => liveFiles })
  Object.defineProperty(input, 'value', { set: () => { liveFiles.length = 0 } })
  fireEvent.change(input)
  const grant = within(screen.getByRole('dialog', { name: 'Enable file management' }))
  expect(api.upload).not.toHaveBeenCalled()

  fireEvent.click(grant.getByRole('button', { name: 'Enable' }))
  expect(await screen.findByText('Uploaded notes.md.')).toBeVisible()
  expect(api.upload).toHaveBeenCalledExactlyOnceWith('ws_notes', '.', file)
})

it('skips a declined replacement and only retries an approved replacement', async () => {
  api.getGrant.mockResolvedValue({ granted: true })
  const file = new File(['new notes'], 'notes.md')
  const conflict = new WorkspaceUploadConflictError('File already exists.')
  api.upload.mockRejectedValueOnce(conflict).mockRejectedValueOnce(conflict)
  api.upload.mockResolvedValue({ name: file.name, path: file.name })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  const input = renderManager()
  await screen.findByText('This folder is empty')

  fireEvent.change(input, { target: { files: [file] } })
  await waitFor(() => expect(confirm).toHaveBeenCalledWith('Replace the existing file "notes.md"?'))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Upload files' })).toBeEnabled())
  expect(api.upload).toHaveBeenCalledTimes(1)
  expect(screen.queryByText('Uploaded notes.md.')).not.toBeInTheDocument()

  fireEvent.change(input, { target: { files: [file] } })
  expect(await screen.findByText('Uploaded notes.md.')).toBeVisible()
  expect(api.upload.mock.calls).toEqual([
    ['ws_notes', '.', file],
    ['ws_notes', '.', file],
    ['ws_notes', '.', file, true],
  ])
})
