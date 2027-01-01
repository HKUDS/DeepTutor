import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef, useState } from 'react'
import { expect, it } from 'vitest'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'

function Menu({ moveOn = false }: { moveOn?: boolean }) {
  const [open, setOpen] = useState(false)
  const root = useMenuPopover<HTMLDivElement>(open, setOpen)
  const next = useRef<HTMLInputElement>(null)
  return (
    <>
      <div ref={root}>
        <button aria-haspopup="menu" onClick={() => setOpen(value => !value)}>Open</button>
        {open && (
          <div role="menu">
            <input aria-label="Filter" />
            <button role="menuitem" onClick={() => { setOpen(false); if (moveOn) next.current?.focus() }}>One</button>
            <button role="menuitem">Two</button>
          </div>
        )}
      </div>
      <input ref={next} aria-label="Next" />
      <p>Outside</p>
    </>
  )
}
const trigger = () => screen.getByRole('button', { name: 'Open' })
const item = (name: string) => screen.getByRole('menuitem', { name })

it('leaves Escape and the arrows to an input method that is composing', () => {
  render(<Menu />)
  fireEvent.click(trigger())
  const filter = screen.getByRole('textbox', { name: 'Filter' })
  filter.focus()
  for (const composing of [{ isComposing: true }, { keyCode: 229 }]) {
    fireEvent.keyDown(filter, { key: 'ArrowDown', ...composing })
    expect(filter).toHaveFocus()
    fireEvent.keyDown(filter, { key: 'Escape', ...composing })
    expect(screen.getByRole('menu')).toBeInTheDocument()
  }
  fireEvent.keyDown(filter, { key: 'ArrowDown' })
  expect(item('One')).toHaveFocus()
  fireEvent.keyDown(item('One'), { key: 'Escape' })
  expect(screen.queryByRole('menu')).toBeNull()
  expect(trigger()).toHaveFocus()
})

it('returns focus to the trigger after a choice made by keyboard', async () => {
  const user = userEvent.setup()
  render(<Menu />)
  trigger().focus()
  await user.keyboard('{Enter}')
  expect(item('One')).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(screen.queryByRole('menu')).toBeNull()
  expect(trigger()).toHaveFocus()
})

it('does not take focus from where the choice moved it', async () => {
  const user = userEvent.setup()
  render(<Menu moveOn />)
  trigger().focus()
  await user.keyboard('{Enter}{Enter}')
  expect(screen.queryByRole('menu')).toBeNull()
  expect(screen.getByRole('textbox', { name: 'Next' })).toHaveFocus()
})

it('leaves focus alone when a pointer chooses or dismisses', async () => {
  const user = userEvent.setup()
  render(<Menu />)
  await user.click(trigger())
  await user.keyboard('{ArrowDown}')
  await user.click(item('One'))
  expect(screen.queryByRole('menu')).toBeNull()
  expect(trigger()).not.toHaveFocus()
  await user.click(trigger())
  await user.click(screen.getByText('Outside'))
  expect(screen.queryByRole('menu')).toBeNull()
  expect(trigger()).not.toHaveFocus()
})
