import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { FileText } from 'lucide-react'
import type { ComponentProps } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { InstanceCrumb, type CrumbItem } from '@/components/layout/LocationCrumbs'
import { FeatureCrumb } from '@/components/sidebar/PageBar'
import { initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
initI18n('en')

const docs = (count: number): CrumbItem[] =>
  Array.from({ length: count }, (_, index) => ({ id: `d${index}`, label: `Doc ${index}` }))
const item = (name: string) => screen.getByRole('menuitem', { name })
const press = (key: string) => fireEvent.keyDown(document.activeElement!, { key })

/** Each open asks for the list; `loads[n]` answers the nth. */
let loads: { answer: (rows: CrumbItem[]) => Promise<void>; fail: () => Promise<void> }[]
const load = () =>
  new Promise<CrumbItem[]>((resolve, reject) => {
    loads.push({
      answer: rows => act(async () => resolve(rows)),
      fail: () => act(async () => reject(new Error('offline'))),
    })
  })
const onCreate = vi.fn()
const onSelect = vi.fn()
const trigger = () => screen.getByRole('button', { name: 'Here' })
const toggle = () => {
  trigger().focus()
  fireEvent.click(trigger())
}
function show(props: Partial<ComponentProps<typeof InstanceCrumb>> = {}) {
  render(
    <InstanceCrumb label="Here" menuLabel="Docs" currentId="d2" load={load} onSelect={onSelect} {...props} />
  )
  toggle()
}
const withCreate = { create: { label: 'New doc', onSelect: onCreate } }

beforeEach(() => {
  loads = []
  onCreate.mockClear()
  onSelect.mockClear()
})

describe('InstanceCrumb focus', () => {
  it.each([
    ['with a way to create', withCreate],
    ['with only actions below the list', { onRename: vi.fn() }],
    ['with rows alone', {}],
  ])('ends on the current row on the first open and on the next, %s', async (_, props) => {
    show(props)
    await loads[0].answer(docs(4))
    expect(item('Doc 2')).toHaveFocus()
    press('Escape')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(trigger()).toHaveFocus()
    toggle()
    expect(item('Doc 2')).toHaveFocus()
    await loads[1].answer(docs(4))
    expect(item('Doc 2')).toHaveFocus()
  })

  it('does not create when Enter follows a list that has answered', async () => {
    const user = userEvent.setup()
    show(withCreate)
    await loads[0].answer(docs(4))
    await user.keyboard('{Enter}')
    expect(onCreate).not.toHaveBeenCalled()
    expect(onSelect).toHaveBeenCalledWith(docs(4)[2])
    expect(trigger()).toHaveFocus()
  })

  it.each([4, 8])('leaves the reader where they moved while %i rows were loading', async count => {
    show({ ...withCreate, onRename: vi.fn() })
    expect(item('New doc')).toHaveFocus()
    press('ArrowDown')
    expect(item('Rename')).toHaveFocus()
    await loads[0].answer(docs(count))
    expect(item('Rename')).toHaveFocus()
  })

  it('focuses the search once there are more than seven rows', async () => {
    show(withCreate)
    await loads[0].answer(docs(7))
    expect(screen.queryByRole('textbox')).toBeNull()
    press('Escape')
    toggle()
    await loads[1].answer(docs(8))
    // The current row had focus untouched, so the longer list may take it.
    expect(screen.getByRole('textbox', { name: 'Search' })).toHaveFocus()
    press('ArrowDown')
    expect(item('New doc')).toHaveFocus()
  })

  it('recovers when a fresh list drops the focused row', async () => {
    show(withCreate)
    await loads[0].answer(docs(4))
    press('Escape')
    toggle()
    await loads[1].answer(docs(2))
    expect(item('New doc')).toHaveFocus()
    press('ArrowDown')
    expect(item('Doc 0')).toHaveFocus()
  })

  it('keeps the search focused when the current row is past the first page', async () => {
    show({ currentId: 'd70' })
    await loads[0].answer(docs(80))
    expect(screen.queryByRole('menuitem', { name: 'Doc 70' })).toBeNull()
    expect(screen.getByRole('textbox', { name: 'Search' })).toHaveFocus()
  })

  it.each(['empty', 'failed'])('stays usable by keyboard with an %s list and nothing else to focus', async state => {
    show()
    if (state === 'empty') await loads[0].answer([])
    else await loads[0].fail()
    expect(screen.getByText(state === 'empty' ? 'Nothing here yet' : 'Failed to load')).toBeInTheDocument()
    expect(trigger()).toHaveFocus()
    press('ArrowDown')
    expect(trigger()).toHaveFocus()
    press('Escape')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(trigger()).toHaveFocus()
  })
})

it('opens the feature menu on the current feature, wraps by arrows and returns on Escape', () => {
  const pages = ['Books', 'Reading', 'Notes'].map(label => ({ href: `/${label}`, label, icon: FileText }))
  render(
    <FeatureCrumb
      {...({ section: { label: 'Learning', pages }, page: pages[2] } as unknown as ComponentProps<typeof FeatureCrumb>)}
    />
  )
  fireEvent.click(screen.getByRole('button', { name: 'Notes' }))
  expect(item('Notes')).toHaveFocus()
  press('ArrowDown')
  expect(item('Books')).toHaveFocus()
  press('ArrowUp')
  expect(item('Notes')).toHaveFocus()
  press('Escape')
  expect(screen.queryByRole('menu')).toBeNull()
  expect(screen.getByRole('button', { name: 'Notes' })).toHaveFocus()
})
