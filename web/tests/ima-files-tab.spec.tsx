import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import ImaFilesTab from '@/components/knowledge/ImaFilesTab'
import { listImaFiles } from '@/features/knowledge/api/files'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))
vi.mock('@/features/knowledge/api/files', () => ({ listImaFiles: vi.fn() }))

it('browses remote folders, appends the next page, and refreshes the current folder', async () => {
  const list = vi.mocked(listImaFiles).mockImplementation(async (_kb, folder, cursor) => {
    if (!folder) return { folders: [{ id: 'notes', name: 'Notes' }], files: [], next_cursor: '' }
    if (!cursor)
      return { folders: [], files: [{ id: '1', name: 'Limits.md' }], next_cursor: 'next' }
    return { folders: [], files: [{ id: '2', name: 'Series.md' }], next_cursor: '' }
  })

  render(<ImaFilesTab kbName="admin:kb:Course" title="Course" />)
  fireEvent.click(await screen.findByRole('button', { name: 'Notes' }))
  expect(await screen.findByText('Limits.md')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
  expect(await screen.findByText('Series.md')).toBeTruthy()
  expect(screen.getByText('Limits.md')).toBeTruthy()
  expect(list).toHaveBeenCalledWith('admin:kb:Course', 'notes', 'next')

  list.mockRejectedValueOnce(new Error('IMA unavailable'))
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  expect((await screen.findByRole('alert')).textContent).toBe('IMA unavailable')
  expect(screen.queryByText('This folder is empty')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Back' }))
  expect(await screen.findByRole('button', { name: 'Notes' })).toBeTruthy()
})
