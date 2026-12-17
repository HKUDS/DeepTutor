'use client'

import { CalendarDays } from 'lucide-react'

import { useId, useMemo, useState, startTransition, type ReactNode } from 'react'
import dynamic from 'next/dynamic'
import { usePathname, useRouter } from 'next/navigation'
import { m, useReducedMotion } from 'framer-motion'
import { MessageCircle, Search, Columns3, PenLine, type LucideIcon } from 'lucide-react'
import {
  HomeShelfIcon,
  LearningShelfIcon,
  PartnersShelfIcon,
  PersonalizationShelfIcon,
  ResourcesShelfIcon,
} from './ShelfIcons'
import { useTranslation } from 'react-i18next'
import Tooltip from '@/shared/ui/Tooltip'
import { categoryForPath, type NavigationCategory } from '@/lib/navigation'
import { NavigationRow, OverviewRow, Section } from './NavigationPrimitives'
import {
  EXTENSION_STATIC_GATES,
  extensionPageEntries,
  extensionShelfEntries,
  extensionTopNavEntries,
} from '@/extensions/.generated/registry'
import type { ExtensionGateState, ExtensionTopNavEntry } from '@/extensions/types'
import { useExtensionGates } from '@/extensions/gates'
import { navVisibleUnderPolicy, surfacesVisible } from './nav-entries'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { navigateTask } from '@/lib/workspace-scope'
import { SHORTCUTS } from '@/lib/shortcuts'
import type { LearningSessions } from './LearningNavigation'

// Feature libraries load when their category opens, not in every workspace.
const LearningNavigation = dynamic(() =>
  import('./LearningNavigation').then(module => module.LearningNavigation)
)
const PartnerNavigation = dynamic(() =>
  import('./PartnerNavigation').then(module => module.PartnerNavigation)
)
const ResourcesNavigation = dynamic(() =>
  import('./ResourcesNavigation').then(module => module.ResourcesNavigation)
)
const PersonalizationNavigation = dynamic(() =>
  import('./ResourcesNavigation').then(module => module.PersonalizationNavigation)
)

export interface CategoryItem {
  id: NavigationCategory
  label: string
  icon: LucideIcon
  href: string
  account: boolean
  /** A plugin-declared shelf: selecting it opens its page directly. */
  plugin?: boolean
  /** The shelf this plugin entry follows, used to keep declaration order. */
  after?: string
}

/**
 * The shelves, workspace content first. Partners and personalization belong
 * to the account — the same in every workspace — and sit past a divider so
 * the bar itself says which half a switch of workspace changes.
 */
const CORE_CATEGORIES: readonly CategoryItem[] = [
  { id: 'home', label: 'navigation.home', icon: HomeShelfIcon, href: '/chat', account: false },
  { id: 'learning', label: 'navigation.learning', icon: LearningShelfIcon, href: '/learning', account: false },
  { id: 'resources', label: 'navigation.resources', icon: ResourcesShelfIcon, href: '/space', account: false },
  { id: 'partners', label: 'navigation.partners', icon: PartnersShelfIcon, href: '/partners', account: true },
  {
    id: 'personalization',
    label: 'navigation.personalization',
    icon: PersonalizationShelfIcon,
    href: '/personalization',
    account: true,
  },
]

function placeTopNav(
  categories: CategoryItem[],
  topNav: readonly ExtensionTopNavEntry[],
  allowedSurfaces: readonly string[] | null
): CategoryItem[] {
  const next = [...categories]
  for (const entry of topNav) {
    if (!surfacesVisible(entry.surfaces, allowedSurfaces)) continue
    const category: CategoryItem = {
      id: entry.id,
      label: entry.label,
      icon: entry.icon,
      href: entry.href,
      account: false,
      plugin: true,
      after: entry.after,
    }
    let anchor = -1
    for (let index = next.length - 1; index >= 0; index -= 1) {
      if (next[index].id === entry.after || next[index].after === entry.after) {
        anchor = index
        break
      }
    }
    if (anchor < 0) {
      for (let index = next.length - 1; index >= 0; index -= 1) {
        if (!next[index].account) {
          anchor = index
          break
        }
      }
    }
    next.splice(anchor + 1, 0, category)
  }
  return next
}

/** The sidebar shelves for this render, plugin top-level entries included. */
export function resolveCategories(
  gates: ExtensionGateState,
  allowedSurfaces: readonly string[] | null
): CategoryItem[] {
  const categories = CORE_CATEGORIES.filter(item =>
    navVisibleUnderPolicy(item.href, allowedSurfaces)
  )
  return placeTopNav(categories, extensionTopNavEntries(gates), allowedSurfaces)
}

export const CATEGORIES: readonly CategoryItem[] = resolveCategories(EXTENSION_STATIC_GATES, null)

export function useCategoryNavigation() {
  const pathname = usePathname()
  const { learningPolicy } = useAuthStatus()
  const gates = useExtensionGates()
  const allowedSurfaces = learningPolicy?.allowedSurfaces ?? null
  const categories = useMemo(
    () => resolveCategories(gates, allowedSurfaces),
    [gates, allowedSurfaces]
  )
  const [visited, setVisited] = useState<NavigationCategory[]>([])
  const [selection, setSelection] = useState<{
    pathname: string
    category: NavigationCategory
  } | null>(null)
  const desired = selection?.pathname === pathname ? selection.category : categoryForPath(pathname)
  const category = categories.find(item => item.id === desired)?.id ?? categories[0]?.id ?? 'home'
  return {
    category,
    categories,
    visited,
    select: (next: NavigationCategory) => {
      startTransition(() => {
        setVisited(previous => [...new Set([...previous, category, next])])
        setSelection({ pathname, category: next })
      })
    },
    allowedSurfaces: learningPolicy?.allowedSurfaces ?? null,
  }
}
type Navigation = ReturnType<typeof useCategoryNavigation>

export function CategoryTabs({
  nav,
  collapsed,
  onSearch,
}: {
  nav: Navigation
  collapsed: boolean
  /** The rail keeps search with its tabs; the open sidebar has it in its header. */
  onSearch?: () => void
}) {
  const { t } = useTranslation()
  const router = useRouter()
  const id = useId()
  const reduced = useReducedMotion()
  const [peek, setPeek] = useState(false)
  const select = (category: CategoryItem) => {
    nav.select(category.id)
    if (collapsed || category.plugin) navigateTask(category.href, router.push)
  }
  const workspace = nav.categories.filter(item => !item.account)
  const account = nav.categories.filter(item => item.account)
  // The account's shelves fold into a small pair while the workspace is in
  // use, and open under the pointer, under focus, or once one is selected.
  const tucked = !collapsed && !peek && !account.some(item => item.id === nav.category)
  const tab = (item: CategoryItem) => {
    const index = nav.categories.indexOf(item)
    const active = nav.category === item.id
    return (
      <Tooltip
        key={item.id}
        label={t(item.label)}
        description={item.account ? t('navigation.accountShelf') : undefined}
        side={collapsed ? 'right' : 'bottom'}
        shortcut={SHORTCUTS.category(index)}
        // The active tab already prints its name — unless an account shelf's
        // longer label is truncated, so those keep theirs.
        suppressed={!collapsed && active && !item.account}
      >
        <button
          id={`category-${item.id}`}
          type="button"
          role="tab"
          aria-controls="category-content"
          aria-label={t(item.label)}
          aria-selected={active}
          tabIndex={active ? 0 : -1}
          onKeyDown={event => {
            const delta = ['ArrowRight', 'ArrowDown'].includes(event.key)
              ? 1
              : ['ArrowLeft', 'ArrowUp'].includes(event.key)
                ? -1
                : 0
            if (!delta && !['Home', 'End'].includes(event.key)) return
            event.preventDefault()
            const next =
              event.key === 'Home'
                ? 0
                : event.key === 'End'
                  ? nav.categories.length - 1
                  : (index + delta + nav.categories.length) % nav.categories.length
            select(nav.categories[next])
            event.currentTarget
              .closest('[role="tablist"]')
              ?.querySelectorAll<HTMLButtonElement>('[role="tab"]')
              [next]?.focus()
          }}
          onClick={() => select(item)}
          className={active ? 'is-active' : ''}
        >
          {active && (
            <m.span
              layoutId={`category-pill-${id}`}
              className="dt-category-pill"
              transition={{ duration: reduced ? 0 : 0.22, ease: [0.22, 1, 0.36, 1] }}
            />
          )}
          <item.icon size={20} strokeWidth={1.6} />
          <span>{t(item.label)}</span>
        </button>
      </Tooltip>
    )
  }
  return (
    <div className={`dt-category-bar ${collapsed ? 'is-collapsed' : ''}`}>
      <div
        role="tablist"
        aria-label={t('navigation.categories')}
        aria-orientation={collapsed ? 'vertical' : 'horizontal'}
      >
        {workspace.map(tab)}
        {account.length > 0 && (
          <>
            {workspace.length > 0 && <span aria-hidden className="dt-category-divider" />}
            <div
              className={`dt-account-tabs ${tucked ? 'is-tucked' : ''}`}
              onPointerEnter={event => {
                if (event.pointerType !== 'touch') setPeek(true)
              }}
              onPointerLeave={() => setPeek(false)}
              onFocus={() => setPeek(true)}
              onBlur={event => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setPeek(false)
              }}
            >
              {account.map(tab)}
            </div>
          </>
        )}
      </div>
      {onSearch && (
        <Tooltip label={t('navigation.search')} side={collapsed ? 'right' : 'bottom'} shortcut={SHORTCUTS.search}>
          <button type="button" className="dt-nav-icon" aria-label={t('navigation.search')} aria-haspopup="dialog" onClick={onSearch}>
            <Search size={16} strokeWidth={1.6} />
          </button>
        </Tooltip>
      )}
    </div>
  )
}

export function CategoryBody({
  nav,
  collapsed,
  sessions,
  learningSessions,
}: {
  nav: Navigation
  collapsed: boolean
  /** The home shelf's conversation records. */
  sessions: ReactNode
  /** Learning conversations, filed by the learning shelf under their records. */
  learningSessions?: LearningSessions
}) {
  const { t } = useTranslation()
  const gates = useExtensionGates()
  // Page plugins that belong to this shelf, in their shipped position.
  const pluginRows = extensionShelfEntries(gates, 'home').filter(entry =>
    surfacesVisible(entry.surfaces, nav.allowedSurfaces)
  )
  const pluginPages = extensionPageEntries(gates).filter(entry =>
    surfacesVisible(entry.surfaces, nav.allowedSurfaces)
  )
  const pluginCategories = nav.categories.filter(item => item.plugin)
  if (collapsed) return null
  return (
    <div
      id="category-content"
      role="tabpanel"
      aria-labelledby={`category-${nav.category}`}
      className={`dt-category-content ${['partners', 'learning'].includes(nav.category) ? 'dt-category-content-fixed' : ''}`}
    >
      {nav.category === 'home' && (
        <>
          {/* The tutor itself leads the shelf; the tools it works with follow. */}
          {navVisibleUnderPolicy('/chat', nav.allowedSurfaces) && (
            <OverviewRow href="/chat" label={t('navigation.chat')} icon={MessageCircle} />
          )}
          {pluginRows.map(entry => (
            <NavigationRow key={entry.href} href={entry.href} label={t(entry.label)} icon={entry.icon} />
          ))}
          <Section title={t('navigation.workspace')}>
            {[
              { href: '/calendar', label: 'Calendar', icon: CalendarDays },
              { href: '/kanban', label: 'Task Board', icon: Columns3 },
              { href: '/co-writer', label: 'Co-Writer', icon: PenLine },
            ]
              .filter(item => navVisibleUnderPolicy(item.href, nav.allowedSurfaces))
              .map(item => (
                <NavigationRow
                  key={item.href}
                  href={item.href}
                  label={t(item.label)}
                  icon={item.icon}
                />
              ))}
          </Section>
          {sessions}
        </>
      )}
      {(nav.category === 'learning' || nav.visited.includes('learning')) && (
        <div hidden={nav.category !== 'learning'} className="dt-category-panel">
          <LearningNavigation active={nav.category === 'learning'} sessions={learningSessions} />
        </div>
      )}
      {(nav.category === 'partners' || nav.visited.includes('partners')) && (
        <div hidden={nav.category !== 'partners'} className="dt-category-panel">
          <PartnerNavigation active={nav.category === 'partners'} />
        </div>
      )}
      {(nav.category === 'resources' || nav.visited.includes('resources')) && (
        <div hidden={nav.category !== 'resources'}>
          <ResourcesNavigation />
        </div>
      )}
      {(nav.category === 'personalization' || nav.visited.includes('personalization')) && (
        <div hidden={nav.category !== 'personalization'}>
          <PersonalizationNavigation allowedSurfaces={nav.allowedSurfaces} />
        </div>
      )}
      {pluginCategories.map(category =>
        nav.category === category.id || nav.visited.includes(category.id) ? (
          <div key={category.id} hidden={nav.category !== category.id}>
            {pluginPages
              .filter(entry => entry.section === category.id)
              .map(entry => (
                <OverviewRow
                  key={entry.href}
                  href={entry.href}
                  label={t(entry.label)}
                  icon={entry.icon}
                />
              ))}
          </div>
        ) : null
      )}
    </div>
  )
}
