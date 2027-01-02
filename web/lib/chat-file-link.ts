/** Same-origin routes that serve a file already referenced by a conversation. */
export function isChatFileLink(href: string): boolean {
  const isKnowledgeBaseFile = href.startsWith('/api/knowledge-bases/')
  if ((!href.startsWith('/files/') && !isKnowledgeBaseFile) || /[\\\r\n\t]/.test(href)) return false
  const { pathname } = new URL(href, 'http://deeptutor.local')
  if (isKnowledgeBaseFile) {
    return /^\/api\/knowledge-bases\/[^/]+\/files\/.+\.pdf$/i.test(pathname)
  }
  return /^\/files\/(?:workspace-items\/ws_[a-f\d]{32}\/wsi_[a-f\d]{32}|(?:outputs|attachments)\/.+)$/.test(
    pathname
  )
}

/** Map a pasted same-origin file URL back to the route used by the chat viewer. */
export function chatFilePath(href: string, origin?: string): string | undefined {
  if (isChatFileLink(href)) return href
  if (!origin || !/^https?:\/\//i.test(href) || /[\\\r\n\t]/.test(href)) return

  try {
    const url = new URL(href)
    if (url.origin !== origin || url.username || url.password) return
    const path = url.pathname + url.search + url.hash
    return isChatFileLink(path) ? path : undefined
  } catch {
    return undefined
  }
}

/** Published lesson pages render model-written scripts in the lesson sandbox. */
export function isChatVideoLessonLink(href: string): boolean {
  if (!isChatFileLink(href)) return false
  const { pathname } = new URL(href, 'http://deeptutor.local')
  return /^\/files\/outputs\/(?:[^/]+\/)*video_lesson\/(?:[^/]+\/)*[^/]+\.html$/.test(pathname)
}
