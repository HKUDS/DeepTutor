import { act, render, waitFor } from '@testing-library/react'
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useResourceMessageNavigation } from '@/features/chat/controllers/useResourceMessageNavigation'
import type { BranchMessage, BranchSelections } from '@/lib/message-branches'

type Props = {
  targetId: string | null
  routeSessionId: string | null
  loadedSessionId: string | null
  sessionId: string | null
  messages: BranchMessage[]
  selectedBranches: BranchSelections
  mounted: boolean
  showRow: boolean
}

const messages = [
  { id: 1, parentMessageId: null },
  { id: 2, parentMessageId: 1 },
  { id: 3, parentMessageId: null },
  { id: 4, parentMessageId: 3 },
]
const saved = { null: 3 }
const defaults: Props = {
  targetId: '2', routeSessionId: 'session', loadedSessionId: null,
  sessionId: 'session', messages, selectedBranches: saved, mounted: false, showRow: false,
}

function setup(initial: Props) {
  const setNavigationBranches = vi.fn()
  const unavailable = vi.fn()
  const scroll = vi.fn()
  function Harness(props: Props) {
    const containerRef = useRef<HTMLDivElement>(null)
    const autoScroll = useRef(true)
    useResourceMessageNavigation({
      ...props, sessionKey: 'session', containerRef, shouldAutoScrollRef: autoScroll,
      setNavigationBranches, onUnavailable: unavailable,
    })
    return <div ref={containerRef} data-testid="scroll">
      {props.showRow && <div data-chat-message-id="1" data-chat-merged-message-id={props.targetId ?? undefined} />}
    </div>
  }
  const view = render(<Harness {...initial} />)
  const container = view.getByTestId('scroll')
  container.scrollTo = scroll
  return { ...view, rerenderProps: (props: Props) => view.rerender(<Harness {...props} />), setNavigationBranches, unavailable, scroll }
}

describe('resource message navigation', () => {
  it('waits for matching history before selecting or reporting a missing target', async () => {
    const view = setup({ ...defaults, targetId: 'missing' })
    expect(view.setNavigationBranches).not.toHaveBeenCalled()
    expect(view.unavailable).not.toHaveBeenCalled()
    view.rerenderProps({ ...defaults, targetId: 'missing', loadedSessionId: 'session', mounted: true })
    await waitFor(() => expect(view.unavailable).toHaveBeenCalledTimes(1))
    expect(view.setNavigationBranches).not.toHaveBeenCalled()
    view.unmount()
  })

  it('selects a non-current branch, waits for the row, and removes the flash and override', async () => {
    const view = setup({ ...defaults, loadedSessionId: 'session', mounted: true })
    await waitFor(() => expect(view.setNavigationBranches).toHaveBeenCalledWith('session', expect.any(String), { null: 1, '1': 2 }))
    expect(view.scroll).not.toHaveBeenCalled()
    const owner = view.setNavigationBranches.mock.calls[0][1]
    const row = document.createElement('div')
    row.setAttribute('data-chat-message-id', '1')
    row.setAttribute('data-chat-merged-message-id', '2')
    view.getByTestId('scroll').appendChild(row)
    await waitFor(() => expect(view.scroll).toHaveBeenCalledTimes(1))
    expect(row).toHaveClass('turn-flash')
    expect(saved).toEqual({ null: 3 })
    view.unmount()
    expect(row).not.toHaveClass('turn-flash')
    expect(view.setNavigationBranches).toHaveBeenLastCalledWith('session', owner, null)
  })

  it('waits for history, then selects and scrolls an opaque PocketBase id', async () => {
    const opaqueMessages = [
      { id: 'pb_question', parentMessageId: null },
      { id: 'pb_answer', parentMessageId: 'pb_question' },
      { id: 'pb_other', parentMessageId: null },
    ]
    const props = { ...defaults, targetId: 'pb_answer', messages: opaqueMessages, selectedBranches: { null: 'pb_other' } }
    const view = setup(props)
    expect(view.setNavigationBranches).not.toHaveBeenCalled()
    view.rerenderProps({ ...props, loadedSessionId: 'session', mounted: true })
    await waitFor(() => expect(view.setNavigationBranches).toHaveBeenCalledWith('session', expect.any(String), { null: 'pb_question', pb_question: 'pb_answer' }))
    view.rerenderProps({ ...props, loadedSessionId: 'session', mounted: true, showRow: true })
    await waitFor(() => expect(view.scroll).toHaveBeenCalledTimes(1))
    view.unmount()
  })

  it('removes the temporary highlight after its animation', () => {
    vi.useFakeTimers()
    try {
      const view = setup({ ...defaults, loadedSessionId: 'session', mounted: true })
      const row = document.createElement('div')
      row.dataset.chatMessageId = '2'
      act(() => { view.getByTestId('scroll').appendChild(row) })
      act(() => { vi.advanceTimersByTime(0) })
      // Deliver the MutationObserver notification before advancing the flash timer.
      return Promise.resolve().then(() => {
        expect(row).toHaveClass('turn-flash')
        act(() => { vi.advanceTimersByTime(1300) })
        expect(row).not.toHaveClass('turn-flash')
        view.unmount()
      }).finally(() => vi.useRealTimers())
    } catch (error) {
      vi.useRealTimers()
      throw error
    }
  })

  it('reports a target that cannot mount without hanging indefinitely', () => {
    vi.useFakeTimers()
    try {
      const view = setup({ ...defaults, loadedSessionId: 'session', mounted: true })
      expect(view.unavailable).not.toHaveBeenCalled()
      act(() => { vi.advanceTimersByTime(5000) })
      expect(view.unavailable).toHaveBeenCalledTimes(1)
      expect(view.scroll).not.toHaveBeenCalled()
      view.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('cancels a pending arrival when the URL target is removed', async () => {
    const view = setup({ ...defaults, loadedSessionId: 'session', mounted: true })
    await waitFor(() => expect(view.setNavigationBranches).toHaveBeenCalledTimes(1))
    const owner = view.setNavigationBranches.mock.calls[0][1]
    view.rerenderProps({ ...defaults, targetId: null, loadedSessionId: 'session', mounted: true })
    expect(view.setNavigationBranches).toHaveBeenLastCalledWith('session', owner, null)
    const row = document.createElement('div')
    row.dataset.chatMessageId = '2'
    view.getByTestId('scroll').appendChild(row)
    await Promise.resolve()
    expect(view.scroll).not.toHaveBeenCalled()
    expect(view.unavailable).not.toHaveBeenCalled()
    view.unmount()
  })

  it('does not act on history from a different session', () => {
    const view = setup({ ...defaults, loadedSessionId: 'other', mounted: true })
    expect(view.setNavigationBranches).not.toHaveBeenCalled()
    expect(view.unavailable).not.toHaveBeenCalled()
  })
})
