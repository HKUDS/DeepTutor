import { useState } from 'react'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import type { SourceCandidate, SourceLibrary } from '@/hooks/useTopicSourceLibrary'
import { initI18n } from '@/i18n/init'

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({}),
  usePathname: () => '/learning/books',
}))
initI18n('en')
const source = (workspace: string, label: string): SourceCandidate => ({
  key: `${workspace}:book:1`,
  kind: 'book',
  sourceId: '1',
  label,
  detail: '',
  available: true,
  content_workspace_id: workspace,
  content_workspace_name: workspace || 'Default workspace',
})
const library: SourceLibrary = {
  books: [source('', 'Original book'), source('Research', 'Research book')],
  notebooks: [],
  knowledgeBases: [],
  chats: [],
  questionSets: [],
  drafts: [],
  partners: [],
  failures: [],
}
function Picker() {
  const [selected, setSelected] = useState(new Set<string>())
  return (
    <SourcesStep
      library={library}
      loading={false}
      selected={selected}
      onToggle={key => setSelected(previous => new Set([...previous, key]))}
      childLists={{}}
      onExpand={vi.fn()}
    />
  )
}
it('preserves chosen sources while searching', () => {
  window.history.replaceState({}, '', '/learning/books?dt_workspace=destination')
  render(<Picker />)
  expect(screen.queryByLabelText('Filter by workspace')).toBeNull()
  fireEvent.click(screen.getByRole('tab', { name: /Books/ }))
  fireEvent.click(screen.getByRole('button', { name: /Original book/ }))
  fireEvent.click(screen.getByRole('button', { name: /Research book/ }))
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Search materials'), { target: { value: 'Original' } })
  expect(screen.queryByRole('button', { name: /Research book/ })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Original book/ })).toHaveAttribute(
    'aria-pressed',
    'true'
  )
  expect(window.location.search).toBe('?dt_workspace=destination')
})

it('picks a source type from the mobile bottom sheet and closes on Escape', () => {
  render(<Picker />)
  const trigger = screen.getByRole('button', { name: /Source type/ })
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog')
  fireEvent.click(within(dialog).getByRole('button', { name: /Books/ }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: /Original book/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Source type/ })).toHaveTextContent('Books')

  fireEvent.click(screen.getByRole('button', { name: /Source type/ }))
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('closes the mobile bottom sheet when the viewport reaches the desktop breakpoint', () => {
  let desktop = false
  const listeners = new Set<() => void>()
  const original = window.matchMedia
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((query: string) => ({
      get matches() {
        return desktop
      },
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: (_type: string, listener: () => void) => {
        listeners.add(listener)
      },
      removeEventListener: (_type: string, listener: () => void) => {
        listeners.delete(listener)
      },
      dispatchEvent: vi.fn(() => false),
    })),
  })
  try {
    render(<Picker />)
    fireEvent.click(screen.getByRole('button', { name: /Source type/ }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(document.body.style.overflow).toBe('hidden')

    desktop = true
    act(() => {
      for (const listener of listeners) listener()
    })

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.body.style.overflow).toBe('')
    expect(listeners.size).toBe(0)
  } finally {
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: original })
  }
})
