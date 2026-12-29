import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { WorkspaceResourcePicker } from '@/components/workspaces/WorkspaceResourcePicker'
import { inheritedWorkspaceResources, type WorkspaceResources } from '@/lib/workspaces-api'
import {
  knowledgeBaseIdentity,
  knowledgeBaseMapGet,
  knowledgeBaseRef,
  knowledgeBaseRefKeys,
  knowledgeBaseSetHas,
  sameKnowledgeBase,
} from '@/lib/knowledge-helpers'

const fixture = vi.hoisted(() => ({ catalog: vi.fn() }))
vi.mock('@/lib/workspaces-api', async importOriginal => ({
  ...(await importOriginal<object>()),
  getWorkspaceResources: fixture.catalog,
}))
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, string>) => {
      const translated = { Settings: 'Einstellungen', 'Account library': 'Kontobibliothek' }[key as 'Settings' | 'Account library'] ?? key
      return translated.replace('{{resource}}', values?.resource ?? '')
    },
  }),
}))
afterEach(cleanup)

function Picker({ initial = inheritedWorkspaceResources() }: { initial?: WorkspaceResources }) {
  const [value, setValue] = useState(initial)
  return (
    <>
      <WorkspaceResourcePicker value={value} onChange={setValue} />
      <output data-testid="policy">{JSON.stringify(value)}</output>
    </>
  )
}

it('preserves inherited access and supports an explicit empty selection per resource type', async () => {
  fixture.catalog.mockResolvedValue({
    skills: [{ id: 'research', name: 'Research', source: 'account' }],
    mcp: [],
    knowledge_bases: [],
  })
  render(<Picker />)
  expect(screen.getByTestId('policy')).toHaveTextContent('"skills":null')
  fireEvent.change(screen.getByRole('combobox', { name: 'Skills assignment mode' }), {
    target: { value: 'selected' },
  })
  expect(screen.getByTestId('policy')).toHaveTextContent('"skills":[]')
  fireEvent.click(await screen.findByRole('checkbox', { name: /Research/ }))
  expect(screen.getByTestId('policy')).toHaveTextContent('"skills":["research"]')
  expect(screen.getByTestId('policy')).toHaveTextContent('"mcp":null')
  fireEvent.change(screen.getByRole('combobox', { name: 'Skills assignment mode' }), {
    target: { value: 'inherit' },
  })
  expect(screen.getByTestId('policy')).toHaveTextContent('"skills":null')
  fireEvent.change(screen.getByRole('combobox', { name: 'Skills assignment mode' }), {
    target: { value: 'disabled' },
  })
  expect(screen.getByTestId('policy')).toHaveTextContent('"skills":[]')
  expect(screen.queryByRole('checkbox', { name: /Research/ })).toBeNull()
})

it('keeps stale selections visible and removable instead of silently enabling everything', async () => {
  fixture.catalog.mockResolvedValue({ skills: [], mcp: [], knowledge_bases: [] })
  render(<Picker initial={{ skills: ['deleted'], mcp: [], knowledge_bases: [] }} />)
  expect(screen.getByRole('combobox', { name: 'MCP services assignment mode' })).toHaveValue('disabled')
  const missing = await screen.findByRole('checkbox', { name: /deleted/ })
  expect(missing).toBeChecked()
  fireEvent.click(missing)
  await waitFor(() => expect(screen.getByTestId('policy')).toHaveTextContent('"skills":[]'))
})

it('keeps same-name KB identities distinct while preserving legacy names', () => {
  expect(knowledgeBaseRef({ id: 'account:kb:Math', name: 'Math' })).toBe('account:kb:Math')
  expect(knowledgeBaseRef({ id: 'workspace:ws_a:kb:Math', name: 'Math' })).toBe(
    'workspace:ws_a:kb:Math'
  )
  expect(knowledgeBaseRef({ id: 'user:kb:Math', name: 'Math' })).toBe('Math')
})

it('matches equivalent KB spellings without rewriting the saved reference', () => {
  expect(knowledgeBaseIdentity('account:kb:Math')).toBe('account:kb:Math')
  expect(knowledgeBaseIdentity('user:kb:Math')).toBe('account:kb:Math')
  expect(knowledgeBaseIdentity('admin:kb:Math')).toBe('account:kb:Math')
  expect(knowledgeBaseIdentity('Math')).toBe('account:kb:Math')
  expect(knowledgeBaseIdentity('workspace:ws_a:kb:Math')).toBe('workspace:ws_a:kb:Math')
  expect(sameKnowledgeBase('user:kb:Math', 'account:kb:Math')).toBe(true)
  expect(sameKnowledgeBase('workspace:ws_a:kb:Math', 'workspace:ws_b:kb:Math')).toBe(false)
  expect(knowledgeBaseRefKeys('user:kb:Math')).toEqual(['user:kb:Math', 'account:kb:Math'])
})

it('matches equivalent KB spellings in Set and Map lookups on both sides', () => {
  const libraryKeys = new Set(['Math', 'account:kb:Math'])
  expect(knowledgeBaseSetHas(libraryKeys, 'user:kb:Math')).toBe(true)
  expect(knowledgeBaseSetHas(new Set(['user:kb:Math']), 'Math')).toBe(true)
  expect(knowledgeBaseSetHas(libraryKeys, 'workspace:ws_a:kb:Math')).toBe(false)

  expect(knowledgeBaseMapGet({ Math: 'Math' }, 'user:kb:Math')).toBe('Math')
  expect(
    knowledgeBaseMapGet({ 'account:kb:Math': 'Math' }, 'user:kb:Math'),
  ).toBe('Math')
  expect(
    knowledgeBaseMapGet({ 'workspace:ws_a:kb:Math': 'Math' }, 'user:kb:Math'),
  ).toBeUndefined()
})

it('translates fixed source labels but keeps workspace names even when they match translation keys', async () => {
  fixture.catalog.mockResolvedValue({
    skills: [], mcp: [], knowledge_bases: [
      { id: 'workspace:ws_a:kb:Math', name: 'Math', workspace_id: 'ws_a', provenance_label: 'Settings' },
      { id: 'workspace:ws_b:kb:Math', name: 'Math', workspace_id: 'ws_b', provenance_label: 'Account library' },
      { id: 'account:kb:Math', name: 'Math', workspace_id: '', provenance_label: 'Account library' },
    ],
  })
  render(<Picker initial={{ skills: null, mcp: null, knowledge_bases: ['workspace:ws_a:kb:Math'] }} />)
  expect(await screen.findByRole('checkbox', { name: 'Math Settings' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Math Account library' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Math Kontobibliothek' })).not.toBeChecked()
  expect(screen.queryByText('Einstellungen')).toBeNull()
})
