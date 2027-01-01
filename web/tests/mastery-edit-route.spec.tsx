import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { EditTopicRouteDialog } from '@/components/space/learning/EditTopicRouteDialog'
import { initI18n } from '@/i18n/init'
import { updateMasteryTopicMap, type MasteryTopic } from '@/lib/learning-api'

vi.mock('@/lib/learning-api', () => ({ updateMasteryTopicMap: vi.fn() }))
initI18n('en')

it('opens an empty outline without an error but still refuses to save it', () => {
  const topic = {
    path_id: 'path',
    path_revision: 1,
    metadata: { description: '' },
    map: { modules: [] as MasteryTopic['map']['modules'] },
  } as MasteryTopic
  render(
    <EditTopicRouteDialog
      topic={topic}
      onClose={vi.fn()}
      onSaved={vi.fn()}
      returnFocusRef={{ current: null }}
    />
  )
  const save = screen.getByRole('button', { name: 'Save' })
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByText('No outline yet')).toBeInTheDocument()
  expect(save).toBeDisabled()
  fireEvent.click(save)
  expect(updateMasteryTopicMap).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Add module' }))
  expect(screen.queryByText('No outline yet')).toBeNull()
  expect(save).toBeEnabled()
  fireEvent.change(screen.getByLabelText('Module 1 name'), { target: { value: ' ' } })
  expect(screen.getByText('Module name cannot be blank.')).toBeInTheDocument()
  expect(save).toBeDisabled()
})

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
