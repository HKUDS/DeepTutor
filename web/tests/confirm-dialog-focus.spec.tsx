import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, useEffect, useRef, useState, type ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))

// jsdom has no layout and only a simulated Tab: these cover who holds focus and
// who hears a key, not whether a browser would let focus reach its own toolbar.

const button = (name: string) => screen.getByRole('button', { name })
const dialog = (name = 'Discard?') => screen.getByRole('alertdialog', { name })

function Page({
  onConfirm,
  keepsTrigger = true,
  focusNext = false,
  children,
}: {
  onConfirm?: () => Promise<void>
  /** Whether the opener is still there after confirming. */
  keepsTrigger?: boolean
  focusNext?: boolean
  children?: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const next = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (done && focusNext) next.current?.focus()
  }, [done, focusNext])
  return (
    <>
      <button>Before</button>
      {(keepsTrigger || !done) && <button onClick={() => setOpen(true)}>Start over</button>}
      <input ref={next} aria-label="Next" />
      <ConfirmDialog
        open={open}
        title="Discard?"
        confirmLabel="Discard"
        busy={busy}
        onCancel={() => setOpen(false)}
        onConfirm={async () => {
          if (onConfirm) {
            setBusy(true)
            try {
              await onConfirm()
            } catch {
              setBusy(false)
              return
            }
            setBusy(false)
          }
          setOpen(false)
          setDone(true)
        }}
      >
        {children}
      </ConfirmDialog>
    </>
  )
}

const cleanups: (() => void)[] = []
afterEach(() => cleanups.splice(0).forEach(run => run()))
/** Stand in for an overlay underneath that closes on Escape from `target`. */
function escapeListener(target: Window | Document) {
  const heard = vi.fn()
  const listen = (event: Event) => {
    if ((event as KeyboardEvent).key === 'Escape') heard()
  }
  target.addEventListener('keydown', listen)
  cleanups.push(() => target.removeEventListener('keydown', listen))
  return heard
}

it('starts on Cancel and keeps Tab inside in both directions', async () => {
  const user = userEvent.setup()
  render(<Page />)
  await user.click(button('Start over'))
  expect(button('Cancel')).toHaveFocus()
  await user.tab()
  expect(button('Discard')).toHaveFocus()
  await user.tab()
  expect(button('Close')).toHaveFocus()
  await user.tab({ shift: true })
  expect(button('Discard')).toHaveFocus()
})

it('includes controls in the body in the Tab order', async () => {
  const user = userEvent.setup()
  render(<Page><a href="#why">Why</a></Page>)
  await user.click(button('Start over'))
  await user.tab({ shift: true })
  expect(screen.getByRole('link', { name: 'Why' })).toHaveFocus()
  await user.tab({ shift: true })
  expect(button('Close')).toHaveFocus()
  await user.tab({ shift: true })
  expect(button('Discard')).toHaveFocus()
})

it.each([false, true])('returns focus to the opener after Escape and Cancel (strict: %s)', async strict => {
  const user = userEvent.setup()
  render(strict ? <StrictMode><Page /></StrictMode> : <Page />)
  await user.click(button('Start over'))
  expect(button('Cancel')).toHaveFocus()
  await user.tab()
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(button('Start over')).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(button('Cancel')).toHaveFocus()
  await user.keyboard('{Enter}')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(button('Start over')).toHaveFocus()
})

it('returns focus when the caller unmounts it instead of closing it', () => {
  const view = (open: boolean) => (
    <>
      <button>Opener</button>
      {open && <ConfirmDialog open title="Discard?" confirmLabel="Discard" onConfirm={vi.fn()} onCancel={vi.fn()} />}
    </>
  )
  const { rerender } = render(view(false))
  button('Opener').focus()
  rerender(view(true))
  expect(button('Cancel')).toHaveFocus()
  rerender(view(false))
  expect(button('Opener')).toHaveFocus()
})

it('settles quietly when confirming removes the opener', async () => {
  const user = userEvent.setup()
  render(<Page keepsTrigger={false} />)
  await user.click(button('Start over'))
  await user.click(button('Discard'))
  expect(screen.queryByRole('button', { name: 'Start over' })).toBeNull()
  expect(document.body).toHaveFocus()
})

it('leaves focus where the caller puts it after confirming', async () => {
  const user = userEvent.setup()
  render(<Page focusNext />)
  await user.click(button('Start over'))
  await user.click(button('Discard'))
  expect(screen.getByRole('textbox', { name: 'Next' })).toHaveFocus()
})

it('holds focus and swallows Escape while busy, then offers Cancel after a failure', async () => {
  const user = userEvent.setup()
  const underneath = escapeListener(document)
  let fail!: () => void
  render(<Page onConfirm={() => new Promise((_, reject) => { fail = () => reject(new Error('offline')) })} />)
  await user.click(button('Start over'))
  await user.click(button('Discard'))
  expect(button('Cancel')).toBeDisabled()
  expect(dialog()).toHaveFocus()
  await user.tab()
  expect(dialog()).toHaveFocus()
  await user.tab({ shift: true })
  expect(dialog()).toHaveFocus()
  await user.keyboard('{Escape}')
  expect(dialog()).toBeInTheDocument()
  expect(underneath).not.toHaveBeenCalled()
  await act(async () => fail())
  expect(button('Cancel')).toHaveFocus()
  await user.keyboard('{Escape}')
  expect(button('Start over')).toHaveFocus()
})

it('closes one layer per Escape, whether the overlay underneath listens on document or window', async () => {
  const user = userEvent.setup()
  const onDocument = escapeListener(document)
  const onWindow = escapeListener(window)
  const onParent = vi.fn()
  render(
    <div role="dialog" aria-modal="true" aria-label="Settings" onKeyDown={event => event.key === 'Escape' && onParent()}>
      <Page />
    </div>
  )
  await user.click(button('Start over'))
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  for (const heard of [onDocument, onWindow, onParent]) expect(heard).not.toHaveBeenCalled()
  expect(button('Start over')).toHaveFocus()
  await user.keyboard('{Escape}')
  for (const heard of [onDocument, onWindow, onParent]) expect(heard).toHaveBeenCalledOnce()
})

it('leaves the keys to a dialog opened on top of it', () => {
  const cancelUnder = vi.fn()
  const cancelTop = vi.fn()
  const view = (top: boolean) => (
    <>
      <ConfirmDialog open title="Under" confirmLabel="OK" onConfirm={vi.fn()} onCancel={cancelUnder} />
      <ConfirmDialog open={top} title="Top" confirmLabel="OK" onConfirm={vi.fn()} onCancel={cancelTop} />
    </>
  )
  const { rerender } = render(view(false))
  rerender(view(true))
  const under = within(dialog('Under')).getByRole('button', { name: 'Cancel' })
  const last = within(dialog('Top')).getByRole('button', { name: 'OK' })
  last.focus()
  fireEvent.keyDown(last, { key: 'Tab' })
  expect(within(dialog('Top')).getByRole('button', { name: 'Close' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(cancelTop).toHaveBeenCalledOnce()
  expect(cancelUnder).not.toHaveBeenCalled()
  rerender(view(false))
  expect(under).toHaveFocus()
  fireEvent.keyDown(under, { key: 'Escape' })
  expect(cancelUnder).toHaveBeenCalledOnce()
})

it('brings focus back in when it was dropped on the page', () => {
  render(<Page />)
  fireEvent.click(button('Start over'))
  ;(document.activeElement as HTMLElement).blur()
  expect(document.body).toHaveFocus()
  fireEvent.keyDown(document.body, { key: 'Tab' })
  expect(button('Close')).toHaveFocus()
})
