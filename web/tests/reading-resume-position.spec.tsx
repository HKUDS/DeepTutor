import { act, render, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { initI18n } from '@/i18n/init'

initI18n('en')

const api = vi.hoisted(() => ({
  getReadingPosition: vi.fn(async () => ({ locator: 35, source_anchor: '' })),
  saveReadingPosition: vi.fn(async () => undefined),
}))

/** The PDF view is stubbed down to "remember the last jump it was handed". */
const view = vi.hoisted(() => ({
  jump: undefined as undefined | null | { locator: number; nonce: number },
  locate: null as null | ((locator: number) => void),
  navigate: null as null | ((locator: number, nonce?: number) => void),
}))

vi.mock('@/lib/reading-api', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ...api,
  fetchExport: vi.fn(),
  getMaterial: vi.fn(async () => null),
}))

vi.mock('@/components/reading/PdfDocumentView', () => ({
  PdfDocumentView: ({
    jump,
    onVisibleLocatorChange,
    onPositionChange,
  }: {
    jump: null | { locator: number; nonce: number }
    onVisibleLocatorChange: (locator: number) => void
    onPositionChange: (locator: number, nonce?: number) => void
  }) => {
    view.jump = jump
    view.locate = onVisibleLocatorChange
    view.navigate = onPositionChange
    return <div data-testid="doc" />
  },
}))

vi.mock('@/lib/auth', () => ({
  fetchAuthStatus: vi.fn(async () => null),
}))

vi.mock('@/components/reading/TextUnitView', () => ({
  TextUnitView: () => null,
  unitLabel: () => 'page',
}))

vi.mock('@/components/reading/AnnotationList', () => ({
  AnnotationList: () => null,
}))

const material = {
  material_id: 'm1',
  title: 'A long book',
  filename: 'book.pdf',
  unit: 'page',
  mime: 'application/pdf',
  render_mode: 'pdf',
  has_raw_view: true,
  unit_count: 100,
  unit_refs: [],
}

vi.mock('@/context/ReadingContext', () => ({
  useReading: () => ({
    material,
    annotations: [],
    loading: false,
    error: '',
    openMaterial: vi.fn(),
    closeMaterial: vi.fn(),
    saveMark: vi.fn(),
    removeMark: vi.fn(),
    mergeMark: vi.fn(),
    dismissError: vi.fn(),
    setError: vi.fn(),
    reportViewport: vi.fn(),
  }),
}))

const { ReaderPane } = await import('@/components/reading/ReaderPane')

describe('resuming the stored reading position', () => {
  beforeEach(() => {
    view.jump = undefined
    view.locate = null
    view.navigate = null
    api.getReadingPosition.mockClear()
    api.saveReadingPosition.mockClear()
  })

  it('keeps the resume jump when the chat session arrives after it', async () => {
    const { rerender } = render(<ReaderPane onClose={() => undefined} sessionId={null} />)
    await waitFor(() => expect(view.jump?.locator).toBe(35))

    // The session id settles after the stored position came back. The
    // history reset that follows must not drop the pending resume jump —
    // the PDF may still be loading and has not scrolled anywhere yet.
    rerender(<ReaderPane onClose={() => undefined} sessionId="s1" />)
    await act(async () => undefined)

    expect(view.jump?.locator).toBe(35)
    expect(api.getReadingPosition).toHaveBeenCalledTimes(1)
  })

  it('stops re-applying the resume once the view has left page 1', async () => {
    const { rerender } = render(<ReaderPane onClose={() => undefined} sessionId={null} />)
    await waitFor(() => expect(view.jump?.locator).toBe(35))
    act(() => view.locate?.(35))

    rerender(<ReaderPane onClose={() => undefined} sessionId="s1" />)
    await act(async () => undefined)

    expect(view.jump ?? null).toBeNull()
  })

  it('only starts confirmed writes within the existing mount debounce', async () => {
    vi.useFakeTimers()
    try {
      const first = render(<ReaderPane onClose={() => undefined} sessionId="first" />)
      act(() => view.locate?.(1))
      await act(() => vi.advanceTimersByTimeAsync(400))
      expect(api.saveReadingPosition).not.toHaveBeenCalled()

      act(() => view.navigate?.(4))
      first.unmount()
      await act(() => vi.advanceTimersByTimeAsync(400))
      expect(api.saveReadingPosition).not.toHaveBeenCalled()

      const next = render(<ReaderPane onClose={() => undefined} sessionId="next" />)
      act(() => view.navigate?.(1))
      await act(() => vi.advanceTimersByTimeAsync(400))
      expect(api.saveReadingPosition).toHaveBeenCalledExactlyOnceWith("m1", {
        locator: 1, source_anchor: "", percentage: 0.01,
      })
      next.unmount()
    } finally {
      vi.useRealTimers()
    }
  })
})
