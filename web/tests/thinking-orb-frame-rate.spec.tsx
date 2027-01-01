import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ThinkingOrb } from '@/vendor/thinking-orbs'
import { resolvePreset } from '@/vendor/thinking-orbs/presets'

const draw = vi.hoisted(() => vi.fn())
vi.mock('@/vendor/thinking-orbs/engine/registry', () => ({
  MODE_DRAWS: new Proxy({}, { get: () => draw }),
}))

let callbacks: Map<number, FrameRequestCallback>
let nextId: number
let intersect: IntersectionObserverCallback
let visibility: DocumentVisibilityState
let reducedMotion: boolean

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] })
  callbacks = new Map()
  nextId = 0
  visibility = 'visible'
  reducedMotion = false
  draw.mockClear()
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility)
  vi.stubGlobal('matchMedia', () => ({
    matches: reducedMotion,
    addEventListener() {},
    removeEventListener() {},
  }))
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: IntersectionObserverCallback) { intersect = callback }
    observe() {}
    disconnect() {}
  })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    setTransform() {},
    clearRect() {},
  } as unknown as CanvasRenderingContext2D)
  vi.stubGlobal('requestAnimationFrame', vi.fn((callback: FrameRequestCallback) => {
    callbacks.set(++nextId, callback)
    return nextId
  }))
  vi.stubGlobal('cancelAnimationFrame', (id: number) => callbacks.delete(id))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function setIntersection(isIntersecting: boolean) {
  act(() => intersect([{ isIntersecting } as IntersectionObserverEntry], {} as IntersectionObserver))
}

function setVisibility(next: DocumentVisibilityState) {
  visibility = next
  act(() => document.dispatchEvent(new Event('visibilitychange')))
}

function displayFrameAt(time: number) {
  vi.advanceTimersByTime(time - performance.now())
  const pending = [...callbacks.values()]
  callbacks.clear()
  act(() => pending.forEach(callback => callback(time)))
}

describe('ThinkingOrb frame rate', () => {
  it.each([60, 144, 240])('draws about 20 times per second on a %i Hz display', refreshRate => {
    render(<ThinkingOrb theme="light" speed={2} />)
    expect(draw).toHaveBeenCalled()
    draw.mockClear()
    setIntersection(true)
    const frameCount = refreshRate * 5
    for (let i = 1; i <= frameCount; i++) displayFrameAt(Math.ceil(i * 5000 / frameCount))

    expect(draw).toHaveBeenCalledTimes(100)
    expect(requestAnimationFrame).toHaveBeenCalledTimes(101)
    expect(draw.mock.lastCall?.[2]).toBeCloseTo(5 * resolvePreset('working', 64).speed * 2)
  })

  it('draws once after a stalled frame, then returns to its normal cadence', () => {
    render(<ThinkingOrb theme="light" />)
    draw.mockClear()
    setIntersection(true)
    displayFrameAt(5)
    displayFrameAt(1782)
    expect(draw).toHaveBeenCalledTimes(1)
    displayFrameAt(1799)
    expect(draw).toHaveBeenCalledTimes(1)
    displayFrameAt(1803)
    expect(draw).toHaveBeenCalledTimes(2)
  })

  it('limits each mounted orb when IntersectionObserver is unavailable', () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    render(<><ThinkingOrb theme="light" /><ThinkingOrb theme="dark" /></>)
    draw.mockClear()
    for (let i = 1; i <= 60; i++) displayFrameAt(Math.ceil(i * 1000 / 60))
    expect(draw).toHaveBeenCalledTimes(40)
  })

  it('cancels pending work offscreen and when hidden, then resumes once visible', () => {
    const view = render(<ThinkingOrb theme="light" />)
    draw.mockClear()
    setIntersection(true)
    displayFrameAt(16)
    setIntersection(false)
    expect(vi.getTimerCount()).toBe(0)
    displayFrameAt(200)
    expect(draw).not.toHaveBeenCalled()
    setIntersection(true)
    setVisibility('hidden')
    expect(callbacks.size).toBe(0)
    displayFrameAt(400)
    setVisibility('visible')
    setIntersection(true)
    expect(callbacks.size).toBe(1)
    displayFrameAt(416)
    expect(draw).toHaveBeenCalledTimes(1)
    view.unmount()
    expect(vi.getTimerCount()).toBe(0)
    expect(callbacks.size).toBe(0)
  })

  it.each(['paused', 'reduced motion'])('draws one static frame with %s', preference => {
    reducedMotion = preference === 'reduced motion'
    render(<ThinkingOrb theme="light" paused={preference === 'paused'} />)
    if (!reducedMotion) setIntersection(true)
    const initialDraws = draw.mock.calls.length
    expect(initialDraws).toBeGreaterThan(0)
    displayFrameAt(1000)
    expect(draw).toHaveBeenCalledTimes(initialDraws)
    expect(requestAnimationFrame).not.toHaveBeenCalled()
    if (reducedMotion) expect(draw.mock.lastCall?.[2]).toBe(0.6)
  })
})
