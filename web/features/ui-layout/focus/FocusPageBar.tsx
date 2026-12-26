'use client'

import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { useEffect, useRef } from 'react'
import { ChevronLeft, Menu, SquarePen } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useSidebarDrawer } from '@/components/layout/AppShell'
import { usePageSlotRef } from '@/components/layout/PageChrome'
import { useShelves } from '@/components/sidebar/PageBar'
import { locatePage, type PageSection } from '@/components/sidebar/page-sections'
import { useDevice } from '@/hooks/useDevice'
import { navigateTask } from '@/lib/workspace-scope'
import { isPlacePage } from './places'

/**
 * The top of every page. On a page of its own: the place it belongs to, the
 * page's actions, and the place's other pages as tabs. Inside one record: a
 * step back to the page that lists it, then the record's name. The page
 * hands up its parts through `PageBarSlot`, as it does for the modern bar.
 */
export function FocusPageBar() {
  const { t } = useTranslation()
  const pathname = usePathname() ?? ''
  const router = useRouter()
  const { isMobile } = useDevice()
  const drawer = useSidebarDrawer()
  const instanceRef = usePageSlotRef('instance')
  const metaRef = usePageSlotRef('meta')
  const actionsRef = usePageSlotRef('actions')
  const located = locatePage(pathname, useShelves())
  // Readers and note pages carry a toolbar of their own.
  if (!located) return null
  const { section, page } = located
  const exact = isPlacePage(page.href, pathname)
  const chat = section.id === 'chat' && page.href === '/chat'
  const tabs = exact && section.id !== 'chat' && section.pages.length > 1
  // The calendar's own toolbar needs a row to itself on a phone.
  const slots = !(isMobile && pathname === '/calendar')
  return (
    <header
      className="dt-page-bar dt-focus-bar"
      data-exact={(exact && !chat) || undefined}
      data-place={section.id}
      data-chat={chat || undefined}
      data-tabs={tabs || undefined}
    >
      <div className="dt-focus-bar-row">
        <button
          type="button"
          className="dt-nav-icon dt-focus-menu"
          aria-label={t('Open navigation')}
          onClick={() => drawer?.open()}
        >
          <Menu size={19} strokeWidth={1.7} />
        </button>
        {!chat &&
          (exact ? (
            // The page's own <h1> stays in the page for assistive technology.
            <span aria-hidden className="dt-focus-title">
              {tabs ? section.label : page.label}
            </span>
          ) : (
            <Link href={page.href} prefetch={false} className="dt-focus-back">
              <ChevronLeft size={17} strokeWidth={1.8} />
              <span className="truncate">{page.label}</span>
            </Link>
          ))}
        {slots && (
          <>
            <div ref={instanceRef} className="dt-page-bar-instance" />
            {exact && !chat && <div ref={metaRef} className="dt-page-bar-meta" />}
            <div ref={actionsRef} className="dt-page-bar-actions" />
          </>
        )}
        {chat && !exact && (
          <button
            type="button"
            className="dt-nav-icon dt-focus-menu"
            aria-label={t('navigation.newChat')}
            onClick={() => navigateTask('/chat', router.push)}
          >
            <SquarePen size={18} strokeWidth={1.7} />
          </button>
        )}
      </div>
      {tabs && <PlaceTabs section={section} current={page.href} />}
    </header>
  )
}

function PlaceTabs({ section, current }: { section: PageSection; current: string }) {
  const router = useRouter()
  const rowRef = useRef<HTMLElement>(null)
  // On a narrow screen the row scrolls; the open page's tab is kept in view.
  useEffect(() => {
    const row = rowRef.current
    const tab = row?.querySelector<HTMLElement>('[aria-current="page"]')
    if (row && tab) row.scrollLeft = tab.offsetLeft - (row.clientWidth - tab.offsetWidth) / 2
  }, [current])
  return (
    <nav ref={rowRef} aria-label={section.label} className="dt-focus-tabs">
      {section.pages.map(page => (
        <Link
          key={page.href}
          href={page.href}
          prefetch={false}
          onPointerEnter={() => router.prefetch(page.href)}
          aria-current={page.href === current ? 'page' : undefined}
          className="dt-focus-tab"
        >
          {page.label}
        </Link>
      ))}
    </nav>
  )
}
