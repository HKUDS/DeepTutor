import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { AskUserOptions, extractAskUserPayload } from '@/components/chat/home/AskUserOptions'
import { initI18n } from '@/i18n/init'

initI18n('en')

it('lets the learner inspect all proposed times before answering the calendar card', async () => {
  const row = '2026-12-08 09:00 – 09:45 · Practice 0 · Solve three problems'
  const data = extractAskUserPayload([
    {
      type: 'tool_result',
      source: 'chat',
      stage: 'responding',
      timestamp: 1,
      content: '',
      metadata: {
        tool_name: 'propose_calendar_plan',
        tool_metadata: {
          ask_user: {
            calendar_preview: [row],
            questions: [
              {
                id: 'calendar_plan',
                prompt: 'Create 1 event?',
                options: ['Add to calendar', 'Cancel'],
              },
            ],
          },
        },
      },
    },
  ])
  const submit = vi.fn()
  render(<AskUserOptions data={data!} onSubmit={submit} />)
  fireEvent.click(await screen.findByText('Preview'))
  expect(screen.getByText(row)).toBeVisible()
  expect(submit).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Add to calendar' }))
  expect(submit).toHaveBeenCalledWith({
    text: 'Add to calendar',
    answers: [{ questionId: 'calendar_plan', text: 'Add to calendar' }],
  })
})
