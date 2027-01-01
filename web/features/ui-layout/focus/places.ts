import type { PageSection } from '@/components/sidebar/page-sections'

import { READING_MATERIALS } from '@/lib/learning-routes'

/** The places the sidebar and the phone's tab bar list, in this order. */
const MAIN_PLACES: readonly PageSection['id'][] = ['learning', 'resources', 'schedule', 'partners']

export function mainPlaces(places: PageSection[]): PageSection[] {
  return MAIN_PLACES.flatMap(id => places.filter(place => place.id === id))
}

/** Whether `pathname` is a page of the place itself, not something opened from it. */
export function isPlacePage(href: string, pathname: string): boolean {
  return pathname === href || pathname === READING_MATERIALS
}

/**
 * The place to mark in the sidebar. Wider than `locatePage`, which leaves out
 * readers and note pages because they bring a toolbar of their own.
 */
export function placeOf(pathname: string, places: PageSection[]): PageSection['id'] | undefined {
  let best: { id: PageSection['id']; length: number } | undefined
  for (const place of places)
    for (const { href } of place.pages)
      if ((pathname === href || pathname.startsWith(`${href}/`)) && href.length > (best?.length ?? 0))
        best = { id: place.id, length: href.length }
  return best?.id
}
