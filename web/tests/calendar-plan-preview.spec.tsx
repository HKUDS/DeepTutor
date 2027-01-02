import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { AskUserOptions, extractAskUserPayload } from '@/components/chat/home/AskUserOptions'
import { initI18n } from '@/i18n/init'

initI18n('en')

it.each([
  ['Create 1 event?', 'Add to calendar', '2026-12-08 09:00 – 09:45 · Practice 0 · Solve three problems'],
  ['新增 0 · 修改 1 · 删除 1 (Asia/Shanghai)', '确认修改日历', '修改 · 2026-12-08 09:00 → 2026-12-09 10:00'],
])('lets the learner inspect the proposed changes before choosing %s', async (prompt, confirm, row) => {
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
                prompt,
                options: [confirm, 'Cancel'],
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
  fireEvent.click(screen.getByRole('button', { name: confirm }))
  expect(submit).toHaveBeenCalledWith({
    text: confirm,
    answers: [{ questionId: 'calendar_plan', text: confirm }],
  })
})
