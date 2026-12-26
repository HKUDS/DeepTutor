import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import MasteryTopicPage from '@/app/(shell)/(workspace)/learning/mastery/[pathId]/page'
import { useMasteryOpening } from '@/hooks/useMasteryOpening'
import type { MasteryMode } from '@/lib/mastery-mode'
import { initI18n } from '@/i18n/init'

initI18n('en')
let next = { action: 'review', knowledge_point_name: 'Quadratics', session_id: '' }
const topic = {
  path_id: 'algebra',
  name: 'Algebra',
  metadata: { goal: 'Algebra' },
  sources: [],

  map: { counts: { total: 1, mastered: 1 }, modules: [] },
  session_count: 1,
  reviews: [],
}
vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: 'algebra' }),
  useRouter: () => ({}),
  usePathname: () => '/learning/mastery/algebra',
}))
vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  fetchMasteryTopic: async () => ({ ...topic, next }),
  fetchMasteryTopicSessions: async () => [{ session_id: 'old-outline', mode: 'outline' }],
  fetchMasteryReviewStrategies: async () => ({ strategies: [] }),
}))
vi.mock('@/hooks/useMasteryPathActivity', () => ({
  useMasteryPathActivity: () => ({ revision: 1 }),
}))
vi.mock('@/components/layout/instance-crumbs', () => ({ MasteryPathCrumb: () => null }))
vi.mock('@/components/space/learning/SessionCamp', () => ({ SessionCamp: () => null }))

function Opening({
  pathId,
  mode,
  send,
}: {
  pathId: string
  mode: MasteryMode
  send: (s: string) => boolean
}) {
  useMasteryOpening({
    pathId,
    topicReady: true,
    hasMessages: false,
    sessionLoading: false,
    sessionError: null,
    sessionMode: mode,
    openingMode: mode,
    isStreaming: false,
    submit: send,
  })
  return null
}

describe('the topic review action', () => {
  it('opens a new review when the most recent conversation designed the outline', async () => {
    render(<MasteryTopicPage />)
    expect(await screen.findByRole('link', { name: 'Start this review' })).toHaveAttribute(
      'href',
      '/learning/mastery/algebra/sessions?mode=review'
    )
  })

  it('resumes a pending question in its original conversation', async () => {
    const original = next
    try {
      next = { action: 'answer_pending', knowledge_point_name: 'Quadratics', session_id: 'quiz' }
      render(<MasteryTopicPage />)
      expect(
        await screen.findByRole('link', { name: 'Answer in the original session' })
      ).toHaveAttribute('href', '/learning/mastery/algebra/sessions/quiz')
    } finally {
      next = original
    }
  })

  it("only sends the selected topic's message in its review conversation", async () => {
    const page = render(<MasteryTopicPage />)
    const link = await screen.findByRole('link', { name: 'Start this review' })
    link.addEventListener('click', e => e.preventDefault())
    fireEvent.click(link)
    page.unmount()
    const send = vi.fn(() => true)
    const draft = render(<Opening pathId="biology" mode="study" send={send} />)
    expect(send).not.toHaveBeenCalled()
    draft.rerender(<Opening pathId="algebra" mode="study" send={send} />)
    expect(send).not.toHaveBeenCalled()
    draft.rerender(<Opening pathId="algebra" mode="review" send={send} />)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith(expect.stringContaining('Quadratics'))
  })
})
