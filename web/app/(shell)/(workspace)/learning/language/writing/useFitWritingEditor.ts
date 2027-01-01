import { useLayoutEffect, type RefObject } from 'react'

function fitEditor(editor: HTMLTextAreaElement) {
  if (!editor.clientWidth) return
  const viewport = editor.closest('[data-feature-page]')
  const scrollTop = viewport?.scrollTop ?? 0
  editor.style.height = 'auto'
  editor.style.height = `${editor.scrollHeight}px`
  if (viewport && viewport.scrollTop !== scrollTop) viewport.scrollTop = scrollTop
}

export function useFitWritingEditor(editorRef: RefObject<HTMLTextAreaElement | null>, draft: string, fontSize: number) {
  useLayoutEffect(() => {
    if (editorRef.current) fitEditor(editorRef.current)
  }, [draft, fontSize, editorRef])

  useLayoutEffect(() => {
    const editor = editorRef.current
    const wrapper = editor?.parentElement
    if (!editor || !wrapper) return
    let width = editor.clientWidth
    const observer = new ResizeObserver(() => {
      if (editor.clientWidth === width) return
      width = editor.clientWidth
      fitEditor(editor)
    })
    observer.observe(wrapper)
    const onFontsLoaded = () => fitEditor(editor)
    document.fonts?.addEventListener('loadingdone', onFontsLoaded)
    return () => {
      observer.disconnect()
      document.fonts?.removeEventListener('loadingdone', onFontsLoaded)
    }
  }, [editorRef])
}
