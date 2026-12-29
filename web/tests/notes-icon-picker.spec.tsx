import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import NotePageHead from '@/features/notes/components/NotePageHead'
import type { NotePage } from '@/lib/notes-api'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

const onMetadata = vi.fn()
/** Like the workspace: every render hands the head new callbacks. */
function Head({ icon = '' }: { icon?: string }) {
  const [page, setPage] = useState({ id: 'p', title: 'Page', icon, cover: '' } as NotePage)
  return (
    <NotePageHead
      page={page}
      disabled={false}
      onTitle={title => setPage({ ...page, title })}
      onMetadata={patch => {
        onMetadata(patch)
        setPage({ ...page, ...patch })
      }}
    />
  )
}
const field = () => screen.getByRole('textbox', { name: 'Any emoji' })
const mark = (name: string) => screen.getByRole('menuitemradio', { name })

it('keeps focus in the emoji field while typing, and Enter picks what was typed', async () => {
  const user = userEvent.setup()
  render(<Head />)
  await user.click(screen.getByRole('button', { name: 'Add icon' }))
  expect(mark('📘')).toHaveFocus()
  await user.click(field())
  for (const typed of ['a', 'ab', 'abc']) {
    await user.keyboard(typed.at(-1)!)
    expect(field()).toHaveFocus()
    expect(field()).toHaveValue(typed)
  }
  await user.clear(field())
  await user.paste('🦊')
  expect(field()).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(onMetadata.mock.calls).toEqual([[{ icon: '🦊' }]])
  expect(screen.queryByRole('textbox', { name: 'Any emoji' })).toBeNull()
})

it('closes on Escape, returns to the trigger and forgets the draft', async () => {
  const user = userEvent.setup()
  render(<Head />)
  const trigger = screen.getByRole('button', { name: 'Add icon' })
  await user.click(trigger)
  await user.click(field())
  await user.keyboard('ab{Escape}')
  expect(screen.queryByRole('textbox', { name: 'Any emoji' })).toBeNull()
  expect(trigger).toHaveFocus()
  expect(onMetadata).not.toHaveBeenCalled()
  await user.click(trigger)
  expect(field()).toHaveValue('')
})

it('leaves the field alone while an input method is composing', async () => {
  const user = userEvent.setup()
  render(<Head />)
  await user.click(screen.getByRole('button', { name: 'Add icon' }))
  await user.click(field())
  fireEvent.compositionStart(field())
  fireEvent.change(field(), { target: { value: 'xiao' } })
  for (const key of ['ArrowDown', 'Escape']) {
    fireEvent.keyDown(field(), { key, isComposing: true })
    expect(field()).toHaveFocus()
    expect(field()).toHaveValue('xiao')
  }
  fireEvent.change(field(), { target: { value: '😊' } })
  fireEvent.compositionEnd(field())
  expect(field()).toHaveFocus()
  expect(onMetadata).not.toHaveBeenCalled()
})

it('opens on the current icon and keeps the arrow position when the page renders again', async () => {
  const user = userEvent.setup()
  const { rerender } = render(<Head icon="📗" />)
  await user.click(screen.getByRole('button', { name: 'Change icon' }))
  expect(mark('📗')).toHaveFocus()
  await user.keyboard('{ArrowDown}')
  expect(mark('📙')).toHaveFocus()
  rerender(<Head icon="📗" />)
  expect(mark('📙')).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(onMetadata.mock.calls).toEqual([[{ icon: '📙' }]])
})
