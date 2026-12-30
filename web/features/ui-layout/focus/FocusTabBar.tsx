'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { useShelves } from '@/components/sidebar/PageBar'
import { locatePage } from '@/components/sidebar/page-sections'
import { isPlacePage, mainPlaces } from './places'

/**
 * The places again, under the thumb. Shown on the pages that list things;
 * inside a conversation, a book or a path the content has the whole screen
 * and the top bar's back step leads here.
 */
export function FocusTabBar() {
  const { t } = useTranslation()
  const pathname = usePathname() ?? ''
  const places = useShelves()
  const located = locatePage(pathname, places)
  if (!located || !isPlacePage(located.page.href, pathname)) return null
  const items = [...places.filter(place => place.id === 'chat'), ...mainPlaces(places)]
  return (
    <nav aria-label={t('navigation.categories')} className="dt-focus-tabbar md:hidden">
      {items.map(place => (
        <Link
          key={place.id}
          href={place.pages[0].href}
          prefetch={false}
          aria-current={located.section.id === place.id ? 'page' : undefined}
        >
          <place.icon size={21} strokeWidth={1.6} />
          <span>{place.label}</span>
        </Link>
      ))}
    </nav>
  )
}
