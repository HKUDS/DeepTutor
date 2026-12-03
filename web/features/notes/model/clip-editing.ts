import type { FavoriteSnapshot } from '@/lib/favorite-content'

export interface NoteClipInput {
  title: string
  markdown: string
  sourceUrl: string
  sourceId?: string
  favorite?: FavoriteSnapshot
}
