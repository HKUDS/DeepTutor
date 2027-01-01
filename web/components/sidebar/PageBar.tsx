'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { useDevice } from '@/hooks/useDevice'
import { moduleRouteAvailable, useModules } from '@/hooks/useModules'
import { useCapabilityFilter } from '@/features/capabilities/useCapabilityCatalog'
import { usePageSlotRef } from '@/components/layout/PageChrome'
import { InstanceCrumb } from '@/components/layout/LocationCrumbs'
import { LANGUAGE_LEARNING, LANGUAGE_MODULES } from '@/components/learning/surfaces'
import { usePageArrangement } from '@/features/ui-layout/tokens'
import { useMenuPopover } from '@/shared/ui/useMenuPopover'
import { locatePage, pageSections, type PageEntry, type PageSection } from './page-sections'

/** Keep the feature crumb independent of the page-level switcher and rename controls. */
export function FeatureCrumb({ section, page }: { section: PageSection; page: PageEntry }) {
  const [open, setOpen] = useState(false)
  const rootRef = useMenuPopover<HTMLDivElement>(open, setOpen)
  return (
    <div ref={rootRef} className="relative min-w-0 shrink-0">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(value => !value)}
        className="dt-crumb is-feature"
      >
        <page.icon size={16} strokeWidth={1.6} className="shrink-0 opacity-75" />
        <span className="truncate">{page.label}</span>
      </button>
      {open && (
        <div role="menu" aria-label={section.label} className="dt-popover dt-crumb-panel">
          <div className="dt-menu-label">{section.label}</div>
          {section.pages.map(entry => (
            <Link
              key={entry.href}
              role="menuitem"
              href={entry.href}
              prefetch={false}
              aria-current={entry.href === page.href ? 'page' : undefined}
              onClick={() => setOpen(false)}
              className="dt-menu-item"
            >
              <entry.icon size={16} strokeWidth={1.6} />
              <span className="min-w-0 flex-1 truncate">{entry.label}</span>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

function useShelfInventory() {
  const { t, i18n } = useTranslation()
  const { learningPolicy } = useAuthStatus()
  const isAvailable = useCapabilityFilter()
  const arrangement = usePageArrangement()
  const { modules } = useModules()
  const sections = pageSections({
    t,
    zh: (i18n?.language ?? '').startsWith('zh'),
    allowedSurfaces: learningPolicy?.allowedSurfaces ?? null,
    isAvailable,
    arrangement,
  })
  if (!modules) return { sections, modules }
  // A disabled module's pages only say so when opened; do not link to them.
  const visible = sections
    .map(section => ({
      ...section,
      pages: section.pages.filter(page => moduleRouteAvailable(page.href, modules)),
    }))
    .filter(section => section.pages.length > 0)
  return { sections: visible, modules }
}

export function useShelves() {
  return useShelfInventory().sections
}

/**
 * The shelf and feature entry for a feature page, for views that draw the
 * crumbs in a toolbar of their own (see `OWN_HEADER`).
 */
export function useShelfFeature(href: string) {
  const sections = useShelves()
  for (const section of sections) {
    const page = section.pages.find(entry => entry.href === href)
    if (page) return { section, page }
  }
  return null
}

/**
 * The top of every page: 「feature / the one use of it that is open」 on the
 * left and the page's own actions on the right. The feature opens onto the
 * other features of its sidebar shelf; the page hands up the rest — its
 * instance crumb (see `InstanceCrumb`), its meta and actions — through
 * `PageBarSlot`. Rendered by the route layouts above the page, so pages
 * need no wiring and their own "back to section" links become redundant
 * (modern.css hides them). Which workspace this is shows only in the
 * sidebar: every page here belongs to the current one.
 */
export function PageBar() {
  const { t } = useTranslation()
  const pathname = usePathname() ?? ''
  const { isMobile } = useDevice()
  const instanceRef = usePageSlotRef('instance')
  const metaRef = usePageSlotRef('meta')
  const actionsRef = usePageSlotRef('actions')
  const { sections, modules } = useShelfInventory()
  const located = locatePage(pathname, sections)
  // Phones have their own top row; without the bar, headers keep everything.
  if (!located || isMobile) return null
  // On the feature page itself the bar is the header; under a detail page
  // it locates it, and the page keeps its own title and meta.
  const exact = located.page.href === pathname
  const languageModule =
    located.page.href === LANGUAGE_LEARNING.href
      ? LANGUAGE_MODULES.find(({ href }) => pathname === href || pathname.startsWith(`${href}/`))
      : undefined
  return (
    <nav aria-label={t('navigation.location')} className="dt-page-bar" data-exact={exact || undefined}>
      <FeatureCrumb section={located.section} page={located.page} />
      <div ref={instanceRef} className="dt-page-bar-instance">
        {languageModule && (
          <InstanceCrumb
            label={t(languageModule.title)}
            icon={languageModule.icon}
            menuLabel={t(LANGUAGE_LEARNING.title)}
            currentId={languageModule.href}
            load={async () =>
              LANGUAGE_MODULES.filter(({ href }) => !modules || moduleRouteAvailable(href, modules))
                .map(({ href, title, icon }) => ({ id: href, href, label: t(title), icon }))
            }
          />
        )}
      </div>
      {exact && <div ref={metaRef} className="dt-page-bar-meta" />}
      <div ref={actionsRef} className="dt-page-bar-actions" />
    </nav>
  )
}
