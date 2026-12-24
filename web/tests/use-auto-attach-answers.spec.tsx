import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { useAutoAttachAnswers } from '@/features/chat/inline-answers/useAutoAttachAnswers'
import { RECOVERY_PRINCIPAL_CHANGED } from '@/lib/recovery-principal'

const request = vi.hoisted(() => vi.fn())
vi.mock('@/shared/api/client', () => ({
  apiFetch: request,
  apiUrl: (url: string) => url,
}))

const response = (value: unknown) => ({
  ok: true, json: async () => ({ settings: { auto_attach_answers: value } }),
})
const refresh = (event = 'focus') => act(async () => {
  window.dispatchEvent(new Event(event))
})

beforeEach(() => { request.mockReset() })

test('requires a saved boolean opt-in and fails closed on invalid settings or a fetch error', async () => {
  request.mockResolvedValueOnce(response(true))
  const { result } = renderHook(useAutoAttachAnswers)
  expect(result.current).toBe(false)
  await waitFor(() => expect(result.current).toBe(true))
  expect(request).toHaveBeenCalledWith('/api/settings/chat-starters', expect.anything())
  request.mockResolvedValueOnce(response('true'))
  await refresh()
  expect(result.current).toBe(false)
  request.mockResolvedValueOnce(response(true))
  await refresh('pageshow')
  expect(result.current).toBe(true)
  request.mockRejectedValueOnce(new Error('offline'))
  await refresh()
  expect(result.current).toBe(false)
})

test('an earlier account cannot opt in the next one with a late response', async () => {
  let finish!: (value: ReturnType<typeof response>) => void
  request.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const { result } = renderHook(useAutoAttachAnswers)
  request.mockResolvedValueOnce(response(false))
  await refresh(RECOVERY_PRINCIPAL_CHANGED)
  expect(request.mock.calls[0][1].signal.aborted).toBe(true)
  await act(async () => { finish(response(true)) })
  expect(result.current).toBe(false)
})
