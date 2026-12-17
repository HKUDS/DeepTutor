import { describe, expect, it } from 'vitest'
import { locatePage, pageSections, switchDestination } from '@/components/sidebar/page-sections'
import type { ExtensionGateState } from '@/extensions/types'

const OPEN: ExtensionGateState = { always: true, 'workspace-has-course': true }
const CLOSED: ExtensionGateState = { always: true, 'workspace-has-course': false }

const sections = (allowedSurfaces: string[] | null = null, courseMapAvailable = false) =>
  pageSections({
    t: key => key,
    zh: false,
    allowedSurfaces,
    isAvailable: () => false,
    gates: courseMapAvailable ? OPEN : CLOSED,
  })

describe('page sections', () => {
  it('places each index page in the shelf the sidebar shows it under', () => {
    expect(locatePage('/space/journal', sections())?.section.id).toBe('resources')
    expect(locatePage('/learning', sections())?.section.id).toBe('learning')
    expect(locatePage('/kanban', sections())?.section.id).toBe('home')
    // Account-level pages are the same in every workspace, so show no workspace.
    expect(locatePage('/partners', sections())?.page.account).toBe(true)
    expect(locatePage('/memory', sections())?.page.account).toBe(true)
    expect(locatePage('/kanban', sections())?.page.account).toBeUndefined()
    expect(locatePage('/space', sections())?.page.account).toBeUndefined()
  })

  it('places workspace detail views under their index page', () => {
    expect(locatePage('/learning/books/b1/pages/p1', sections())?.page.href).toBe('/learning/books')
    expect(locatePage('/learning/mastery/path_1', sections())?.page.href).toBe('/learning/mastery')
    expect(locatePage('/learning/reading/folders/f1', sections())?.page.href).toBe('/learning/reading')
    expect(locatePage('/notebooks/abc', sections())?.page.href).toBe('/notebooks')
  })

  it('locates conversations, study sessions and account detail views too', () => {
    expect(locatePage('/chat', sections())?.page.href).toBe('/chat')
    expect(locatePage('/chat/s1', sections())?.page.href).toBe('/chat')
    expect(locatePage('/learning/mastery/path_1/sessions/s1', sections())?.page.href).toBe('/learning/mastery')
    expect(locatePage('/partners/frank', sections())?.page.href).toBe('/partners')
    expect(locatePage('/memory/l1', sections())?.page.href).toBe('/memory')
  })

  it('leaves views that draw the crumbs in their own toolbar alone', () => {
    expect(locatePage('/co-writer/doc', sections())).toBeNull()
    expect(locatePage('/learning/reading/rw_1', sections())).toBeNull()
  })

  it('switches workspace onto the same page, or the list a record lives in', () => {
    expect(switchDestination('/learning/books')).toBe('/learning/books')
    expect(switchDestination('/learning/books/b1')).toBe('/learning/books')
    expect(switchDestination('/learning/reading/rw_1/sessions/s1')).toBe('/learning/reading')
    expect(switchDestination('/chat/s1')).toBe('/chat')
    // The account's pages look the same from every workspace.
    expect(switchDestination('/partners/frank')).toBe('/partners/frank')
    expect(switchDestination('/space/skills')).toBe('/space/skills')
  })

  it('splits the shelves into workspace content and the account', () => {
    expect(sections().map(section => [section.id, Boolean(section.account)])).toEqual([
      ['home', false],
      ['learning', false],
      ['resources', false],
      ['partners', true],
      ['personalization', true],
    ])
    const personalization = sections().find(section => section.id === 'personalization')!
    expect(personalization.pages.map(page => page.href)).toContain('/agents')
    expect(sections().find(section => section.id === 'home')!.pages.map(page => page.href)).not.toContain('/agents')
    expect(locatePage('/space/personas', sections())?.page.account).toBe(true)
  })

  it('promotes a plugin page to its own shelf after Resources only when its gate is open', () => {
    // A Space whose gate is closed has no shelf to offer, and the shelves stay
    // exactly as they were.
    expect(sections(null, false).map(section => section.id)).toEqual([
      'home',
      'learning',
      'resources',
      'partners',
      'personalization',
    ])
    const open = sections(null, true)
    expect(open.map(section => section.id)).toEqual([
      'home',
      'learning',
      'resources',
      'course-map',
      'partners',
      'personalization',
    ])
    const courseMap = open.find(section => section.id === 'course-map')!
    expect(courseMap).toMatchObject({ label: 'Course Map' })
    expect(courseMap.pages).toEqual([
      { href: '/ext/course-map', label: 'Course Map', icon: expect.anything() },
    ])
    // The top-level shelf replaces the old sub-items: neither Home nor
    // Learning shows a second Course Map entry.
    expect(open.find(section => section.id === 'home')!.pages.map(page => page.href)).toEqual([
      '/chat',
      '/calendar',
      '/kanban',
      '/co-writer',
    ])
    expect(
      open.find(section => section.id === 'learning')!.pages.map(page => page.href)
    ).not.toContain('/ext/course-map')
  })

  it('hides the top-level plugin shelf when the learning policy does not allow its surface', () => {
    expect(sections(['books'], true).map(section => section.id)).not.toContain('course-map')
    expect(sections(['reading'], true).map(section => section.id)).toContain('course-map')
  })

  it('locates a plugin page and its detail views in the same shelf as the sidebar', () => {
    expect(locatePage('/ext/course-map', sections(null, true))?.section.id).toBe('course-map')
    expect(locatePage('/ext/course-map', sections(null, true))?.page.href).toBe('/ext/course-map')
    // The lecture hub draws the course's crumbs too, not a bar of its own.
    expect(locatePage('/ext/course-map/lectures/9', sections(null, true))?.page.href).toBe(
      '/ext/course-map'
    )
    expect(locatePage('/ext/course-map/lectures/9', sections(null, false))).toBeNull()
  })

  it('keeps the concept graph under the same Course Map crumb', () => {
    // The graph is a second view of the same course, so its crumb is the
    // course map and not a feature of its own.
    expect(locatePage('/ext/course-map/concepts', sections(null, true))?.page.href).toBe(
      '/ext/course-map'
    )
    expect(locatePage('/ext/course-map/concepts', sections(null, true))?.section.id).toBe(
      'course-map'
    )
    // A Space whose gate is closed has no graph to locate either.
    expect(locatePage('/ext/course-map/concepts', sections(null, false))).toBeNull()
    // Following a concept (`?focus=`) stays the same page.
    expect(switchDestination('/ext/course-map/concepts')).toBe('/ext/course-map')
  })

  it('applies the same gates as the sidebar shelves', () => {
    const learning = sections(['books']).find(section => section.id === 'learning')!
    expect(learning.pages.map(page => page.label)).toEqual(['navigation.createLearning', 'navigation.allLearning', 'Books'])
    // Capability-gated resources stay hidden until the backend registers them.
    const resources = sections().find(section => section.id === 'resources')!
    expect(resources.pages.some(page => page.href === '/whisper')).toBe(false)
  })
})
