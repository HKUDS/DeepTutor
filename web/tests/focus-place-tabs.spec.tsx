import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { BookOpen } from 'lucide-react'
import { FocusPageBar } from '@/features/ui-layout/focus/FocusPageBar'

vi.mock('next/navigation', () => ({
  usePathname: () => '/learning',
  useRouter: () => ({ push: vi.fn(), prefetch: vi.fn() }),
}))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/components/layout/AppShell', () => ({ useSidebarDrawer: () => null }))
vi.mock('@/components/sidebar/PageBar', () => ({
  useShelves: () => [
    {
      id: 'learning',
      label: 'Learning',
      icon: BookOpen,
      pages: ['Overview', 'Books', 'Question Bank', 'Journal'].map((label, index) => ({
        href: index ? `/learning/${index}` : '/learning',
        label,
        icon: BookOpen,
      })),
    },
  ],
}))

let width = { content: 760, view: 560 }
let resized = () => {}
const scrollBy = vi.fn()
beforeEach(() => {
  scrollBy.mockClear()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback
      }
      observe() {
        resized()
      }
      disconnect() {}
    }
  )
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(() => width.content)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width.view)
  HTMLElement.prototype.scrollBy = scrollBy as typeof HTMLElement.prototype.scrollBy
})
const arrows = (root: HTMLElement) =>
  [...root.querySelectorAll('.dt-focus-tabs-more')].map(arrow =>
    arrow.classList.contains('is-before') ? 'before' : 'after'
  )

it('points at the tabs that are out of view, on the side they are on', () => {
  width = { content: 760, view: 560 }
  const { container } = render(<FocusPageBar />)
  const row = screen.getByRole('navigation', { name: 'Learning' })
  expect(arrows(container)).toEqual(['after'])
  fireEvent.click(container.querySelector('.dt-focus-tabs-more')!)
  expect(scrollBy).toHaveBeenCalledWith({ left: 392, behavior: 'smooth' })
  act(() => {
    row.scrollLeft = 90
    fireEvent.scroll(row)
  })
  expect(arrows(container)).toEqual(['before', 'after'])
  act(() => {
    row.scrollLeft = 200
    fireEvent.scroll(row)
  })
  expect(arrows(container)).toEqual(['before'])
  // Every tab stays a link in the Tab order; the arrows add no stops of their own.
  expect(screen.getAllByRole('link').map(tab => tab.textContent)).toEqual([
    'Overview',
    'Books',
    'Question Bank',
    'Journal',
  ])
  expect(container.querySelector('.dt-focus-tabs-more')).toHaveAttribute('tabindex', '-1')
})

it('adds nothing when every tab fits, and notices when they stop fitting', () => {
  width = { content: 900, view: 900 }
  const { container } = render(<FocusPageBar />)
  expect(arrows(container)).toEqual([])
  width = { content: 900, view: 560 }
  act(() => resized())
  expect(arrows(container)).toEqual(['after'])
})
