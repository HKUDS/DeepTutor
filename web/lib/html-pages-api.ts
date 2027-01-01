/** The account's saved HTML pages (see deeptutor/services/creations/pages.py). */
import { invalidateClientCache, withClientCache } from '@/lib/client-cache'
import { requestJson } from '@/shared/api/client'

export interface HtmlPage {
  name: string
  title: string
  description: string
  updated_at: string
}

const CACHE = 'html-pages:'
const at = (name: string) => `/api/creations/pages/${encodeURIComponent(name)}`

export const invalidateHtmlPagesCache = () => invalidateClientCache(CACHE)

export const listHtmlPages = (options?: { force?: boolean }) =>
  withClientCache(
    `${CACHE}list`,
    async () => (await requestJson<{ pages: HtmlPage[] }>('/api/creations/pages')).pages,
    options
  )

export const readHtmlPage = async (name: string) =>
  (await requestJson<HtmlPage & { html: string }>(at(name))).html

export async function deleteHtmlPage(name: string) {
  await requestJson(at(name), { method: 'DELETE' })
  invalidateHtmlPagesCache()
}
