import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import DataImportPanel from '@/features/settings/sections/DataImportPanel'
import type { ImportPreview } from '@/features/settings/api/data-import'

const fixture = vi.hoisted(() => ({
  upload: vi.fn(),
  confirm: vi.fn(),
  select: vi.fn(),
  changed: vi.fn(),
  imported: vi.fn(),
  redirect: vi.fn(),
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: translate }),
}))
function translate(key: string, values?: Record<string, unknown>) {
  return key.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values?.[name]))
}
vi.mock('@/features/settings/api/data-import', async importOriginal => ({
  ...(await importOriginal<typeof import('@/features/settings/api/data-import')>()),
  uploadImportPreview: (...args: unknown[]) => fixture.upload(...args),
  confirmImport: (...args: unknown[]) => fixture.confirm(...args),
}))
vi.mock('@/lib/workspace-scope', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/workspace-scope')>()),
  selectWorkspace: (...args: unknown[]) => fixture.select(...args),
}))
vi.mock('@/lib/session-events', () => ({
  notifySessionsChanged: () => fixture.changed(),
}))
vi.mock('@/lib/api', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  redirectToLogin: (status: number) => fixture.redirect(status),
}))

const preview: ImportPreview = {
  preview_id: 'preview-1',
  expires_at: '2026-12-17T12:00:00+00:00',
  manifest_version: 2,
  app_version: '1.0.0',
  session_backend: 'sqlite',
  conversation_count: 2,
  message_count: 5,
  attachment_count: 1,
  file_count: 3,
  bytes: 1024,
  not_imported: ['notebook'],
  blockers: [],
  warnings: [],
}

beforeEach(() => {
  vi.clearAllMocks()
  fixture.upload.mockImplementation(async (_file: File, progress: (value: number) => void) => {
    progress(0.5)
    return preview
  })
})

function chooseZip(name = 'Laptop export.zip') {
  render(<DataImportPanel label={store => `label:${store}`} onImported={fixture.imported} />)
  fireEvent.change(screen.getByLabelText('Choose ZIP file'), {
    target: { files: [new File(['zip'], name, { type: 'application/zip' })] },
  })
}

it('lists blocking conversations and offers no import', async () => {
  fixture.upload.mockResolvedValue({
    ...preview,
    blockers: [
      {
        code: 'knowledge_base',
        message: 'server text',
        conversations: ['Physics with my notes'],
      },
    ],
  })
  chooseZip()

  expect(await screen.findByText('This ZIP cannot be imported.')).toBeTruthy()
  expect(
    screen.getByText(
      'These conversations use a knowledge base. Importing knowledge bases is not supported yet.'
    )
  ).toBeTruthy()
  expect(screen.getByText('Physics with my notes')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Import/ })).toBeNull()
  expect(fixture.confirm).not.toHaveBeenCalled()
})

it('imports into a named workspace and opens it', async () => {
  fixture.confirm.mockResolvedValue({
    operation_id: 'op-1',
    workspace_id: 'ws_new',
    workspace_name: 'Physics',
    conversation_count: 2,
    attachment_count: 1,
    file_count: 3,
  })
  chooseZip()

  expect(await screen.findByText(/2 conversations · 5 messages/)).toBeTruthy()
  expect(screen.getByText(/label:notebook/)).toBeTruthy()
  const name = screen.getByLabelText('New workspace name') as HTMLInputElement
  expect(name.value).toBe('Laptop export')
  fireEvent.change(name, { target: { value: '  Physics ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Import' }))

  expect(await screen.findByText('Created workspace “Physics” with 2 conversations.')).toBeTruthy()
  expect(fixture.confirm).toHaveBeenCalledWith('preview-1', 'Physics')
  expect(fixture.changed).toHaveBeenCalledOnce()
  expect(fixture.imported).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }))
  expect(fixture.select).toHaveBeenCalledWith('ws_new', '/chat')
})

it('shows a failed import and keeps the preview for another try', async () => {
  fixture.confirm.mockRejectedValue(new Error('Not enough free disk space.'))
  chooseZip()

  fireEvent.click(await screen.findByRole('button', { name: 'Import' }))

  expect((await screen.findByRole('alert')).textContent).toBe('Not enough free disk space.')
  expect(fixture.imported).toHaveBeenCalledOnce()
  expect(screen.queryByText('Open workspace')).toBeNull()
  await waitFor(() =>
    expect((screen.getByRole('button', { name: 'Import' }) as HTMLButtonElement).disabled).toBe(
      false
    )
  )
})

it('rejects a ZIP above the upload limit before uploading', async () => {
  chooseZip()
  await screen.findByText(/2 conversations/)
  const big = new File(['zip'], 'big.zip')
  Object.defineProperty(big, 'size', { value: 1024 ** 3 + 1 })
  fireEvent.change(screen.getByLabelText('Choose ZIP file'), { target: { files: [big] } })

  expect((await screen.findByRole('alert')).textContent).toBe('The ZIP is larger than 1 GiB.')
  expect(fixture.upload).toHaveBeenCalledOnce()
})

it('names the store of every blocker about a newer data format', async () => {
  const newer = (store: string) => ({
    code: 'newer_schema',
    message: `server text ${store}`,
    conversations: [],
    store,
  })
  fixture.upload.mockResolvedValue({ ...preview, blockers: [newer('sessions'), newer('chat')] })
  chooseZip()

  const format = 'This ZIP uses a newer data format. Update DeepTutor before importing it.'
  expect(await screen.findByText(`${format} (label:sessions)`)).toBeTruthy()
  expect(screen.getByText(`${format} (label:chat)`)).toBeTruthy()
})

it('translates known warnings and shows unknown ones as sent', async () => {
  fixture.upload.mockResolvedValue({
    ...preview,
    warnings: [
      { code: 'unknown_presentation', message: 'server text' },
      { code: 'later', message: 'A warning from a newer server.' },
    ],
  })
  chooseZip()

  expect(
    await screen.findByText('Some presented files use an unknown layout and were skipped.')
  ).toBeTruthy()
  expect(screen.getByText('A warning from a newer server.')).toBeTruthy()
})

it('sends an expired login to the sign-in page instead of failing the upload', async () => {
  const { uploadImportPreview } = await vi.importActual<
    typeof import('@/features/settings/api/data-import')
  >('@/features/settings/api/data-import')
  fixture.redirect.mockReturnValue(true)
  class UnauthorizedRequest {
    status = 0
    responseText = '{"detail": "Not authenticated"}'
    withCredentials = false
    upload = {}
    onload: (() => void) | null = null
    onerror: (() => void) | null = null
    open() {}
    send() {
      this.status = 401
      this.onload?.()
    }
  }
  vi.stubGlobal('XMLHttpRequest', UnauthorizedRequest)
  try {
    const settled = vi.fn()
    uploadImportPreview(new File(['zip'], 'a.zip'), () => {}).then(settled, settled)
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(fixture.redirect).toHaveBeenCalledWith(401)
    expect(settled).not.toHaveBeenCalled()
  } finally {
    vi.unstubAllGlobals()
  }
})
