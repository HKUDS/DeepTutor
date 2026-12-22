/**
 * Settings opens over the page it was opened from. The address bar then names
 * Settings while the page underneath is still mounted, so code that reads the
 * address outside React asks here for the page's own path instead.
 */
let coveredPath: string | null = null

export function setCoveredPath(pathname: string | null): void {
  coveredPath = pathname
}

/** True while Settings is open over a live page: its window-level shortcuts must stay quiet. */
export function isPageCovered(): boolean {
  return coveredPath !== null
}

/** The page's own path, whether or not Settings is open over it. */
export function pagePathname(): string {
  return coveredPath ?? window.location.pathname
}

/** Whether the `@modal` slot's route is the settings window; progress is a page of its own. */
export function showsSettings(slot: readonly string[]): boolean {
  const at = slot.indexOf('settings')
  return at !== -1 && at <= 1 && slot[at + 1] !== 'progress'
}
