import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { EditTopicRouteDialog } from '@/components/space/learning/EditTopicRouteDialog'
import { initI18n } from '@/i18n/init'
import { updateMasteryTopicMap, type MasteryTopic } from '@/lib/learning-api'
import { manualTopic } from './fixtures/mastery-manual'

vi.mock('@/lib/learning-api', () => ({ updateMasteryTopicMap: vi.fn() }))
initI18n('en')

it('keeps the draft and its opening revision when the topic refreshes', async () => {
  const topic = {
    path_id: 'path',
    path_revision: 1,
    metadata: { description: '' },
    map: {
      modules: [
        {
          id: 'm',
          order: 0,
          name: 'Algebra',
          knowledge_points: [{ id: 'kp', name: 'Roots', type: 'concept' }],
        },
      ],
    },
  } as MasteryTopic
  const props = { onClose: vi.fn(), onSaved: vi.fn(), returnFocusRef: { current: null } }
  const view = render(<EditTopicRouteDialog topic={topic} {...props} />)
  const name = screen.getByDisplayValue('Algebra')
  fireEvent.change(name, { target: { value: 'Quadratics' } })
  view.rerender(<EditTopicRouteDialog topic={{ ...topic, path_revision: 2 }} {...props} />)
  vi.mocked(updateMasteryTopicMap).mockRejectedValue(new Error('Reload the latest outline'))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Reload the latest outline')).toBeInTheDocument()
  expect(updateMasteryTopicMap).toHaveBeenCalledWith(
    'path',
    [expect.objectContaining({ name: 'Quadratics' })],
    1
  )
  expect(screen.getByDisplayValue('Quadratics')).toBeInTheDocument()
  expect(props.onSaved).not.toHaveBeenCalled()
})

it('validates the count, preserves it on reorder and allows a reset to default', async () => {
  const topic = structuredClone(manualTopic)
  const points = topic.map.modules[0].knowledge_points
  Object.assign(points[1], { type: 'memory', first_pass_target: 2, first_pass_correct: 1 })
  vi.mocked(updateMasteryTopicMap).mockReset().mockResolvedValue(topic)
  const onSaved = vi.fn()
  render(
    <EditTopicRouteDialog
      topic={topic}
      onClose={vi.fn()}
      onSaved={onSaved}
      returnFocusRef={{ current: null }}
    />
  )
  const input = screen.getByRole('spinbutton', {
    name: /Independent correct answers.*Truth tables/,
  })
  const save = screen.getByRole('button', { name: 'Save' })
  expect(input).toHaveValue(2)
  for (const value of ['0', '-2', '1.5']) {
    fireEvent.input(input, { target: { value } })
    expect(save).toBeDisabled()
    expect(input).toBeInvalid()
  }
  fireEvent.input(input, { target: { value: '5' } })
  fireEvent.click(screen.getByRole('button', { name: /Move .*Truth tables.* up/ }))
  expect(screen.getByRole('spinbutton')).toHaveValue(5)
  fireEvent.click(save)
  expect(updateMasteryTopicMap).toHaveBeenCalledWith(
    'manual',
    [
      expect.objectContaining({
        knowledge_points: [
          expect.objectContaining({ id: 'kp2', first_pass_target: 5 }),
          expect.objectContaining({ id: 'kp1' }),
        ],
      }),
    ],
    1
  )
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  fireEvent.input(screen.getByRole('spinbutton'), { target: { value: '' } })
  fireEvent.click(save)
  expect(
    vi.mocked(updateMasteryTopicMap).mock.lastCall?.[1][0].knowledge_points[0].first_pass_target
  ).toBeNull()
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(2))
})

it.each([2, null])('distinguishes incomplete numeric input from clearing target %s', (target) => {
  const topic = structuredClone(manualTopic)
  Object.assign(topic.map.modules[0].knowledge_points[1], {
    type: 'memory', first_pass_target: target,
  })
  render(
    <EditTopicRouteDialog
      topic={topic}
      onClose={vi.fn()}
      onSaved={vi.fn()}
      returnFocusRef={{ current: null }}
    />
  )
  const input = screen.getByRole<HTMLInputElement>('spinbutton')
  const save = screen.getByRole('button', { name: 'Save' })
  // Chromium reports an empty value for both "1e" and an intentional clear.
  const badInput = vi.spyOn(input.validity, 'badInput', 'get').mockReturnValue(true)
  fireEvent.input(input, { target: { value: '' } })
  expect(input).toHaveAttribute('aria-invalid', 'true')
  expect(save).toBeDisabled()
  badInput.mockRestore()
  fireEvent.input(input, { target: { value: '' } })
  expect(input).toHaveAttribute('aria-invalid', 'false')
  expect(save).toBeEnabled()
})

it('clears a count when the learner switches to an explanation-based point', () => {
  const topic = structuredClone(manualTopic)
  render(
    <EditTopicRouteDialog
      topic={topic}
      onClose={vi.fn()}
      onSaved={vi.fn()}
      returnFocusRef={{ current: null }}
    />
  )
  expect(screen.queryByRole('spinbutton')).toBeNull()
  const type = screen.getByRole('combobox', { name: /Truth tables/ })
  fireEvent.change(type, { target: { value: 'procedure' } })
  fireEvent.input(screen.getByRole('spinbutton'), { target: { value: '3' } })
  fireEvent.change(type, { target: { value: 'design' } })
  expect(screen.queryByRole('spinbutton')).toBeNull()
  fireEvent.change(type, { target: { value: 'memory' } })
  expect(screen.getByRole('spinbutton')).toHaveValue(null)
})
