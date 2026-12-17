import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  CategoryBody,
  CategoryTabs,
  resolveCategories,
  type CategoryItem,
} from '@/components/sidebar/CategoryNavigation'
import { LearningNavigation } from '@/components/sidebar/LearningNavigation'
import { CommandPalette } from '@/components/sidebar/CommandPalette'
import type { ExtensionGateState } from '@/extensions/types'
import type { NavigationCategory } from '@/lib/navigation'

const fixture = vi.hoisted(() => ({ courseMap: false, push: vi.fn() }))

vi.mock('@/extensions/course-map/availability', () => ({
  useCourseMapAvailable: () => fixture.courseMap,
}))
vi.mock('next/navigation', () => ({
  usePathname: () => '/ext/course-map',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: fixture.push, replace: vi.fn() }),
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))
vi.mock('@/components/layout/AppShell', () => ({ useSidebarDrawer: () => null }))
vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({ useCapabilityFilter: () => null }))
vi.mock('@/hooks/useLearningIndex', () => ({
  useLearningIndex: () => ({
    loading: false,
    failed: [],
    retry: vi.fn(),
    sources: { books: [], mastery: [], reading: [], watching: [], practice: [] },
  }),
}))
vi.mock('@/hooks/usePartnerNavigation', () => ({
  usePartnerNavigation: () => ({ data: { partners: [], groups: [] } }),
}))

beforeEach(() => {
  fixture.courseMap = false
  fixture.push.mockReset()
  Element.prototype.scrollIntoView = vi.fn()
})

const gates = (open: boolean): ExtensionGateState => ({
  always: true,
  'workspace-has-course': open,
})

const categories = (open: boolean, allowedSurfaces: string[] | null = null) =>
  resolveCategories(gates(open), allowedSurfaces)

function navigation(
  category: NavigationCategory,
  open = true,
  allowedSurfaces: string[] | null = null
) {
  return {
    category,
    categories: categories(open, allowedSurfaces),
    visited: [] as NavigationCategory[],
    select: vi.fn(),
    allowedSurfaces,
  }
}

const shelf = (
  category: NavigationCategory,
  allowedSurfaces: string[] | null = null,
  open = true
) => (
  <CategoryBody
    nav={navigation(category, open, allowedSurfaces)}
    collapsed={false}
    sessions={null}
  />
)

const tabLabels = () =>
  screen.getAllByRole('tab').map(tab => tab.getAttribute('aria-label'))

it('promotes the Course Map to its own top-level tab directly after Resources', () => {
  const closed = render(<CategoryTabs nav={navigation('home', false)} collapsed={false} />)
  expect(screen.queryByRole('tab', { name: 'Course Map' })).toBeNull()
  closed.unmount()

  const nav = navigation('home', true)
  render(<CategoryTabs nav={nav} collapsed={false} />)
  const labels = tabLabels()
  const resources = labels.indexOf('navigation.resources')
  expect(labels[resources + 1]).toBe('Course Map')
  expect(labels.indexOf('Course Map')).toBeGreaterThan(resources)
  expect(labels).toEqual([
    'navigation.home',
    'navigation.learning',
    'navigation.resources',
    'Course Map',
    'navigation.partners',
    'navigation.personalization',
  ])

  fireEvent.click(screen.getByRole('tab', { name: 'Course Map' }))
  expect(nav.select).toHaveBeenCalledWith('course-map')
  expect(fixture.push).toHaveBeenCalledWith('/ext/course-map?dt_workspace=')
})

it('keeps the Course Map out of the Home and Learning shelves', () => {
  const home = render(shelf('home'))
  expect(screen.queryByRole('link', { name: 'Course Map' })).toBeNull()
  home.unmount()

  render(<LearningNavigation />)
  expect(screen.queryByRole('link', { name: 'Course Map' })).toBeNull()
  expect(screen.getByRole('link', { name: 'navigation.allLearning' })).toBeInTheDocument()
})

it('opens the Course Map from its own top-level shelf', () => {
  fixture.courseMap = true
  render(shelf('course-map'))
  const row = screen.getByRole('link', { name: 'Course Map' })
  expect(row).toHaveAttribute('href', '/ext/course-map')
  expect(row).toHaveAttribute('aria-current', 'page')
})

it('hides the top-level Course Map when the Space has none or the policy disallows it', () => {
  const off = render(shelf('home', null, false))
  expect(screen.queryByRole('link', { name: 'Course Map' })).toBeNull()
  off.unmount()

  render(<CategoryTabs nav={navigation('home', true, ['chat'])} collapsed={false} />)
  expect(screen.queryByRole('tab', { name: 'Course Map' })).toBeNull()
})

it('finds the Course Map from the command palette in a course Space', () => {
  const palette = (open: boolean) => (
    <CommandPalette
      open={open}
      onClose={() => {}}
      categories={open ? categories(true) : []}
      allowedSurfaces={null}
      sessions={[]}
      onNewChat={() => {}}
    />
  )
  const off = render(palette(false))
  expect(screen.queryByRole('option', { name: /Course Map/ })).toBeNull()
  off.unmount()

  fixture.courseMap = true
  render(palette(true))
  // The top-level category and the plugin shortcut are the same place, so the
  // palette lists it once.
  expect(screen.getAllByRole('option', { name: /^Course Map/ })).toHaveLength(1)
  // The concept graph is the same feature's second view, so the palette offers
  // both in a Space that has a course.
  expect(screen.getByRole('option', { name: /Concept Graph/ })).toBeInTheDocument()
})

it('keeps the Course Map tab model in the shipped category order', () => {
  const labels = categories(true).map((item: CategoryItem) => item.id)
  expect(labels).toEqual([
    'home',
    'learning',
    'resources',
    'course-map',
    'partners',
    'personalization',
  ])
})
