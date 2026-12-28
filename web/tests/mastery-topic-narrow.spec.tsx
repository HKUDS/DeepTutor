import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef, useState } from 'react'
import { expect, it, vi } from 'vitest'

import { ConfirmDialog } from '@/components/space/learning/ConfirmDialog'
import { PathTitle } from '@/components/space/learning/PathTitle'
import { initI18n } from '@/i18n/init'
import Tooltip from '@/shared/ui/Tooltip'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'

initI18n('en')

// jsdom has no layout: these cases hold the wrapping rules and accessible
// names in place, while actual widths still need checking in a browser.
const page = readFileSync(
  path.resolve(process.cwd(), 'app/(shell)/(workspace)/learning/mastery/[pathId]/page.tsx'),
  'utf8'
)

it.each([
  ['a long phrase', 'Equivalent statements and their proofs '.repeat(5).trim()],
  ['one unbroken word', 'x'.repeat(200)],
])('shows the whole title for %s and keeps renaming available', (_, name) => {
  render(<PathTitle displayName={name} storedName={name} onRename={vi.fn()} />)
  const title = screen.getByRole('heading', { level: 1, name })
  expect(title).toHaveClass('min-w-0', 'break-words')
  expect(title).not.toHaveClass('truncate')
  const rename = screen.getByRole('button', { name: 'Rename' })
  expect(rename).toHaveClass('shrink-0')
  fireEvent.click(rename)
  expect(screen.getByRole('textbox', { name: 'Topic name' })).toHaveValue(name)
})

it('wraps the next step inside its column instead of cutting it off', () => {
  const start = page.indexOf('className="dt-next-up')
  const nextUp = page.slice(start, page.indexOf('</section>', start))
  expect(start).toBeGreaterThan(-1)
  expect(nextUp).not.toMatch(/\btruncate\b/)
  expect(nextUp.match(/className="[^"]*\bbreak-words\b/g)).toHaveLength(2)
  expect(nextUp).toMatch(/<div className="flex min-w-0 [\s\S]*?<div className="min-w-0">/)
  // The action keeps its size beside the wrapped text.
  expect(nextUp.match(/inline-flex h-9 shrink-0/g)).toHaveLength(2)
})

it.each([
  ['Edit materials', 'openMaterials', 'materialsOpen'],
  ['Edit modules', 'openEditor', 'editorOpen'],
])('keeps %s named as an icon and on one line as text', (label, handler, open) => {
  const start = page.indexOf(`<Tooltip label={t("${label}")} suppressed={${open}}>`)
  expect(start).toBeGreaterThan(-1)
  const action = page.slice(start, page.indexOf('</Tooltip>', start))
  expect(action).toContain(`${handler}(event.currentTarget)`)
  // `not-sr-only` resets white-space, so the single line has to be restated.
  expect(action).toMatch(
    new RegExp(
      `<span className="sr-only xl:not-sr-only xl:whitespace-nowrap">\\s*\\{t\\("${label}"\\)\\}`
    )
  )
  expect(action).not.toMatch(/\bhidden\b/)
})

it('names an icon-only action on keyboard focus and steps aside for its dialog', async () => {
  const onClick = vi.fn()
  const action = (suppressed: boolean) => (
    <Tooltip label="Edit materials" suppressed={suppressed}>
      <button type="button" onClick={onClick}>
        <span className="sr-only">Edit materials</span>
      </button>
    </Tooltip>
  )
  const view = render(action(false))
  const button = screen.getByRole('button', { name: 'Edit materials' })
  fireEvent.focus(button)
  await waitFor(() => expect(screen.getByRole('tooltip')).not.toHaveClass('sr-only'))
  fireEvent.click(button)
  expect(onClick).toHaveBeenCalledOnce()

  view.rerender(action(true))
  await waitFor(() => expect(screen.getByRole('tooltip')).toHaveClass('sr-only'))
  expect(button).toHaveAccessibleName('Edit materials')
})

it('closes the More actions menu before any of its dialogs opens', () => {
  const start = page.indexOf('<div ref={moreMenuRef}')
  const menu = page.slice(start, page.indexOf('</PageBarSlot>', start))
  expect(start).toBeGreaterThan(-1)
  expect(page).toContain('useMenuPopover<HTMLDivElement>(moreOpen, setMoreOpen)')
  expect(page).not.toContain('<details')
  expect(menu).toMatch(/ref=\{moreButtonRef\}[\s\S]*?aria-haspopup="menu"[\s\S]*?aria-expanded=\{moreOpen\}/)
  expect(menu.match(/role="menuitem"/g)).toHaveLength(3)
  for (const open of ['setMoveOpen(true)', 'setConfirmAction("reset")', 'setConfirmAction("delete")']) {
    expect(menu.replace(/\s+/g, ' ')).toContain(`setMoreOpen(false); ${open};`)
  }
  // The items are gone by then, so all three dialogs return to the trigger.
  expect(page.match(/returnFocusRef=\{moreButtonRef\}/g)).toHaveLength(3)
})

function MenuWithDialog() {
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const root = useMenuPopover<HTMLDivElement>(open, setOpen)
  return (
    <>
      <div ref={root}>
        <button ref={button} aria-haspopup="menu" onClick={() => setOpen(value => !value)}>
          More actions
        </button>
        {open && (
          <div role="menu">
            <button
              role="menuitem"
              onClick={() => {
                setOpen(false)
                setConfirming(true)
              }}
            >
              Reset progress
            </button>
          </div>
        )}
      </div>
      {confirming && (
        <ConfirmDialog
          title="Reset?"
          description="Synthetic"
          confirmLabel="Confirm"
          cancelLabel="Cancel"
          returnFocusRef={button}
          onConfirm={vi.fn()}
          onClose={() => setConfirming(false)}
        />
      )}
    </>
  )
}

it.each(['pointer', 'keyboard'])('returns to the menu button after a dialog chosen by %s', async (by) => {
  const user = userEvent.setup()
  render(<MenuWithDialog />)
  const button = screen.getByRole('button', { name: 'More actions' })
  if (by === 'pointer') {
    await user.click(button)
    await user.click(screen.getByRole('menuitem', { name: 'Reset progress' }))
  } else {
    button.focus()
    await user.keyboard('{Enter}{Enter}')
  }
  expect(screen.queryByRole('menu')).toBeNull()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Confirm' })).toHaveFocus())
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(button).toHaveFocus()
})
