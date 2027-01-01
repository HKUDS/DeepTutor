import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { CrumbRename } from '@/components/layout/LocationCrumbs'

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

const onCommit = vi.fn()
const onCancel = vi.fn()
/** Stands in for the side panel, which closes on any Escape it hears. */
const panel = vi.fn()

function Rename() {
  const [value, setValue] = useState('Old title')
  return (
    <CrumbRename
      label="Session title"
      value={value}
      onChange={setValue}
      onCommit={() => onCommit(value)}
      onCancel={onCancel}
    />
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  document.addEventListener('keydown', panel)
  return () => document.removeEventListener('keydown', panel)
})

it.each([
  ['isComposing', { isComposing: true }],
  // Safari ends the composition before the key that ended it.
  ['key code 229', { keyCode: 229 }],
])('neither saves nor cancels a half-typed title (%s)', (_, composing) => {
  render(<Rename />)
  const input = screen.getByRole('textbox', { name: 'Session title' })
  fireEvent.change(input, { target: { value: 'Old title zhong' } })
  for (const key of ['Enter', 'Escape']) {
    // True: the input method's own default was not cancelled.
    expect(fireEvent.keyDown(input, { key, ...composing })).toBe(true)
  }
  expect(onCommit).not.toHaveBeenCalled()
  expect(onCancel).not.toHaveBeenCalled()
  expect(panel).not.toHaveBeenCalled()
  expect(input).toHaveValue('Old title zhong')

  // The candidate is in: the next Enter is the reader's.
  fireEvent.change(input, { target: { value: 'Old title 中' } })
  expect(fireEvent.keyDown(input, { key: 'Enter' })).toBe(false)
  expect(onCommit).toHaveBeenCalledExactlyOnceWith('Old title 中')
})

it('still cancels on Escape and saves on leaving', () => {
  render(<Rename />)
  const input = screen.getByRole('textbox', { name: 'Session title' })
  expect(fireEvent.keyDown(input, { key: 'Escape' })).toBe(false)
  expect(onCancel).toHaveBeenCalledOnce()
  expect(onCommit).not.toHaveBeenCalled()
  fireEvent.blur(input)
  expect(onCommit).toHaveBeenCalledOnce()
})
