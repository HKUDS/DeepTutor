import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ChatMessageList } from '@/features/chat/messages'
import type { StreamEvent } from '@/features/chat/model/protocol'
import type { SessionSummary } from '@/lib/session-api'
import { initI18n } from '@/i18n/init'

initI18n('en')

describe('chat message feature', () => {
  it('shows a persisted worker loss beside the saved mastery answer with Retry', async () => {
    const retry = vi.fn()
    render(
      <ChatMessageList
        messages={[{
          id: 23,
          role: 'user',
          content: 'B',
          parentMessageId: null,
          requestSnapshot: { content: 'B', enabledTools: [], knowledgeBases: [], language: 'en' },
          orphanedFailedTurn: {
            turn_id: 'failed-turn', error: 'Worker lost during this turn',
            failure_code: 'worker_lost', retryable: true, finished_at: 1,
          },
        }]}
        isStreaming={false}
        canResendLastTurn
        onResendLastTurn={retry}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )

    expect(screen.getByText('B')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('Worker lost during this turn')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledOnce()
  })

  // Regenerate and Resend used to sit side by side as two identical icons on a
  // turn that had failed. A surface that can take the turn back offers one
  // Retry instead, and hands over the learner's message to edit.
  it('offers one Retry that hands the turn back instead of two identical icons', async () => {
    const retry = vi.fn()
    const user = { id: 7, role: 'user' as const, content: 'Explain DFT', parentMessageId: 3,
      requestSnapshot: { content: 'Explain DFT', enabledTools: [], knowledgeBases: [], language: 'en' } }
    render(
      <ChatMessageList
        messages={[user, { id: 8, role: 'assistant', content: 'The DFT is…', parentMessageId: 7 }]}
        isStreaming={false}
        canResendLastTurn
        onResendLastTurn={vi.fn()}
        onRetryTurn={retry}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )

    expect(screen.queryByRole('button', { name: 'Regenerate' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resend' })).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledWith(expect.objectContaining({ id: 7, content: 'Explain DFT' }))
  })

  it('retries the nearest user on the visible branch across grounding and consecutive assistant rows', async () => {
    const retry = vi.fn()
    const chosen = { id: 3, role: 'user' as const, content: 'Chosen question', parentMessageId: 2 }
    render(
      <ChatMessageList
        messages={[
          { id: 1, role: 'user', content: 'Earlier question', parentMessageId: null },
          { id: 2, role: 'assistant', content: 'Earlier answer', parentMessageId: 1 },
          chosen,
          { id: 4, role: 'user', content: 'Sibling question', parentMessageId: 2 },
          { id: 5, role: 'system', content: 'Grounding', parentMessageId: 3 },
          { id: 6, role: 'assistant', content: 'First answer', parentMessageId: 5 },
          { id: 7, role: 'assistant', content: 'Continued answer', parentMessageId: 6 },
        ]}
        selectedBranches={{ '2': 3 }}
        isStreaming={false}
        onRetryTurn={retry}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )
    expect(screen.queryByText('Grounding')).toBeNull()
    expect(screen.queryByText('Sibling question')).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledWith(chosen)
  })

  it('keeps a merged research report paired with the original question', async () => {
    const retry = vi.fn()
    const question = { id: 1, role: 'user' as const, content: 'Research this topic', parentMessageId: null }
    const result = { type: 'result' as const, source: 'deep_research', content: '', timestamp: 1 }
    const { container } = render(
      <ChatMessageList
        messages={[
          question,
          { id: 2, role: 'assistant', capability: 'deep_research', content: 'Outline', parentMessageId: 1,
            events: [{ ...result, stage: 'decomposing', metadata: { outline_preview: true } }] },
          { id: 3, role: 'user', content: 'Proceed', parentMessageId: 2 },
          { id: 4, role: 'assistant', capability: 'deep_research', content: 'Report', parentMessageId: 3,
            events: [{ ...result, stage: 'reporting', metadata: { response: 'Full research report' } }] },
        ]}
        isStreaming={false}
        onRetryTurn={retry}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )
    const assistants = container.querySelectorAll('[data-chat-message-role="assistant"]')
    expect(assistants).toHaveLength(1)
    expect(assistants[0]).toHaveAttribute('data-chat-message-id', '2')
    expect(assistants[0]).toHaveTextContent('Full research report')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledWith(question)
  })

  it('hides retry when a merged research report belongs to an older branch', () => {
    const result = { type: 'result' as const, source: 'deep_research', content: '', timestamp: 1 }
    render(
      <ChatMessageList
        messages={[
          { id: 'q', role: 'user', content: 'Research', parentMessageId: null },
          { id: 'plan', role: 'assistant', capability: 'deep_research', content: 'Outline', parentMessageId: 'q',
            events: [{ ...result, stage: 'decomposing', metadata: { outline_preview: true } }] },
          { id: 'go', role: 'user', content: 'Proceed', parentMessageId: 'plan' },
          { id: 'report', role: 'assistant', capability: 'deep_research', content: 'Report', parentMessageId: 'go',
            events: [{ ...result, stage: 'reporting', metadata: { response: 'Older report' } }] },
          { id: 'new', role: 'assistant', content: 'Newer answer', parentMessageId: 'q' },
        ]}
        selectedBranches={{ q: 'plan' }}
        isStreaming={false}
        onRetryTurn={vi.fn()}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )
    expect(screen.getByText('Older report')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })

  // The snapshot stores the qualified KB ref, but the reference chip under a
  // sent message used to print that ref verbatim — while the composer chip
  // for the same resource showed its readable name. The label now resolves
  // through the selection catalog, falling back to the ref when unmapped.
  it('labels sent-message KB references with the catalog name, not the raw ref', () => {
    const renderWithKb = (kb: string[], kbDisplayNames?: Record<string, string>) =>
      render(
        <ChatMessageList
          messages={[{
            id: 7,
            role: 'user',
            content: 'Summarize the papers',
            parentMessageId: null,
            requestSnapshot: {
              content: 'Summarize the papers',
              enabledTools: [],
              knowledgeBases: kb,
              language: 'en',
            },
          }]}
          isStreaming={false}
          onCopyAssistantMessage={vi.fn(async () => undefined)}
          onRegenerateMessage={() => undefined}
          kbDisplayNames={kbDisplayNames}
        />,
      )
    // Identity is preserved: an unmapped ref still renders, as itself.
    renderWithKb(['account:kb:legacy_kb'])
    expect(screen.getByText('account:kb:legacy_kb')).toBeVisible()

    const { unmount } = renderWithKb(
      ['workspace:ws-1:kb:example_kb'],
      { 'workspace:ws-1:kb:example_kb': 'example_kb' },
    )
    expect(screen.getByText('example_kb')).toBeVisible()
    expect(screen.queryByText('workspace:ws-1:kb:example_kb')).toBeNull()
    unmount()
  })

  it('renders a user row with keyboard-accessible message actions', async () => {
    const copy = vi.fn(async () => undefined)
    const user = userEvent.setup()
    render(
      <ChatMessageList
        messages={[
          {
            id: 1,
            role: 'user',
            content: 'Explain eigenvectors',
            parentMessageId: null,
          },
        ]}
        isStreaming={false}
        onCopyAssistantMessage={copy}
        onRegenerateMessage={() => undefined}
      />
    )
    expect(screen.getByText('Explain eigenvectors')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Copy' }))
    expect(copy).toHaveBeenCalledWith('Explain eigenvectors')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeVisible()
  })

  // The button used to infer success from the handler's promise *resolving*,
  // so a swallowed clipboard error rendered 已复制 — and, because the label is
  // the aria-label on an aria-live element, announced it to screen readers.
  it('reports a failed copy instead of claiming success', async () => {
    const copy = vi.fn(async () => {
      throw new Error('clipboard unavailable')
    })
    const user = userEvent.setup()
    render(
      <ChatMessageList
        messages={[
          {
            id: 1,
            role: 'user',
            content: 'Explain eigenvectors',
            parentMessageId: null,
          },
        ]}
        isStreaming={false}
        onCopyAssistantMessage={copy}
        onRegenerateMessage={() => undefined}
      />
    )
    await user.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByRole('button', { name: 'Could not copy' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Copied' })).toBeNull()
  })

  // The closing answer used to stream INSIDE the collapsible working-out and
  // hop out of it once the round completed, because where the prose was placed
  // was gated on the same "this round was terminal" signal that decides
  // whether to fold. A round only reveals whether it called tools after its
  // prose is done, so that gate could never be satisfied in time — it just
  // meant the reader watched the answer arrive dressed as reasoning.
  //
  // Placement is structural now: whatever is being written is the answer.
  it('streams the closing answer outside the fold, not inside it', () => {
    const event = (
      type: StreamEvent['type'],
      metadata: Record<string, unknown>,
      content = ''
    ): StreamEvent => ({
      type,
      source: 'chat',
      stage: 'responding',
      content,
      metadata,
      session_id: 's1',
      turn_id: 't1',
      seq: 0,
      timestamp: 0,
    })

    const { container } = render(

        <ChatMessageList
          messages={[
            {
              id: 1,
              role: 'assistant',
              content: 'Let me look that up.\n\nIt was 1957.',
              parentMessageId: null,
              events: [
                event(
                  'content',
                  { call_id: 'round-1', call_kind: 'agent_loop_round' },
                  'Let me look that up.'
                ),
                // Round one turned out to have called a tool, so its prose is
                // commentary and belongs to the working-out.
                event('progress', {
                  call_id: 'round-1',
                  trace_kind: 'call_status',
                  call_state: 'complete',
                  call_role: 'narration',
                  answer_visible: true,
                }),
                event('tool_call', { call_id: 'tool-1' }, 'web_search'),
                event('tool_result', { call_id: 'tool-1' }, 'three results'),
                // Round two is still being written — no completion marker yet.
                event(
                  'content',
                  { call_id: 'round-2', call_kind: 'agent_loop_round' },
                  'It was 1957.'
                ),
              ],
            },
          ]}
          isStreaming
          onCopyAssistantMessage={async () => undefined}
          onRegenerateMessage={() => undefined}
        />

    )

    const fold = container.querySelector('div.grid')
    expect(fold).not.toBeNull()
    expect(fold!.contains(screen.getByText('Let me look that up.'))).toBe(true)
    expect(fold!.contains(screen.getByText('It was 1957.'))).toBe(false)
  })

  // A synchronous throw is what reading `navigator.clipboard.writeText` does
  // on an insecure origin, and `Promise.resolve(onCopy(content))` ran the
  // handler outside the chain, so that throw escaped the button entirely.
  it('catches a handler that throws synchronously', async () => {
    const copy = vi.fn(() => {
      throw new Error('navigator.clipboard is undefined')
    }) as unknown as (content: string) => Promise<void>
    const user = userEvent.setup()
    render(
      <ChatMessageList
        messages={[
          {
            id: 1,
            role: 'user',
            content: 'Explain eigenvectors',
            parentMessageId: null,
          },
        ]}
        isStreaming={false}
        onCopyAssistantMessage={copy}
        onRegenerateMessage={() => undefined}
      />
    )
    await user.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByRole('button', { name: 'Could not copy' })).toBeVisible()
  })
})

describe('empty reply outcomes', () => {
  it.each([
    ['cancelled', 'Turn cancelled', 'Stopped'],
    ['failed', 'Provider quota exceeded', 'Provider quota exceeded'],
    ['legacy', 'Connection timed out', 'Connection timed out'],
    ['empty', '', 'No response was generated. Please try again.'],
  ])('renders %s replies with an explanation', (status, content, expected) => {
    const events: StreamEvent[] = status === 'empty' ? [] : [{
      type: 'error', source: 'chat', stage: '', content, timestamp: 0,
      metadata: status === 'legacy' ? {} : { turn_terminal: true, status },
    }];
    render(<ChatMessageList
      messages={[{ id: 1, role: 'user', content: 'hi' }, { id: 2, role: 'assistant', content: '', events }]}
      isStreaming={false}
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={() => undefined}
      onDeleteTurn={() => undefined}
    />);
    expect(screen.getByText(expected)).toBeVisible();
    if (status === 'cancelled') expect(screen.queryByRole('alert')).toBeNull();
  });
});


describe('unsent message recovery actions', () => {
  const pending = [
    { id: -1, role: 'user' as const, content: 'same outline request', parentMessageId: null, failedSubmission: true },
    { id: -2, role: 'user' as const, content: 'same outline request', parentMessageId: -1, failedSubmission: true },
  ];

  it('offers discard and causal retry for each pending record', async () => {
    const discard = vi.fn(() => true);
    const retry = vi.fn(async () => true);
    const edit = vi.fn();
    render(<ChatMessageList messages={pending} isStreaming={false}
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()}
      onRetryFailedSubmission={retry}
      onDiscardFailedSubmission={discard} onEditMessage={edit} />);
    expect(screen.getAllByText('Not sent')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    const user = userEvent.setup();
    await user.click(screen.getAllByRole('button', { name: 'Discard unsent draft' })[0]);
    expect(discard).toHaveBeenCalledWith(-1);
    await user.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    await user.click(screen.getAllByRole('button', { name: 'Retry' })[1]);
    expect(retry.mock.calls).toEqual([[-1], [-2]]);
  });

  it('blocks recovery mutations while streaming and unsafe retries of incomplete snapshots', () => {
    const { rerender } = render(<ChatMessageList messages={pending} isStreaming
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()}
      onRetryFailedSubmission={vi.fn()} onDiscardFailedSubmission={vi.fn()} />);
    for (const button of screen.getAllByRole('button', { name: /^(Retry|Discard unsent draft)$/ })) {
      expect(button).toBeDisabled();
    }
    rerender(<ChatMessageList messages={[{ ...pending[0], failedSubmissionNeedsReview: true }]}
      isStreaming={false} onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()}
      onRetryFailedSubmission={vi.fn()} onDiscardFailedSubmission={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Discard unsent draft' })).toBeEnabled();
  });

  it('puts the Little Tutor entry under the message its thread was opened from', async () => {
    const onOpen = vi.fn();
    const thread: SessionSummary = {
      id: 't1',
      session_id: 't1',
      title: 'Why twice?',
      created_at: 1,
      updated_at: 0,
      message_count: 2,
      last_message: '',
      status: 'idle',
      preferences: {
        session_kind: 'selection_tutor',
        tutor_source_message_id: 2,
      },
    };
    const { container } = render(
      <ChatMessageList
        messages={[
          { id: 1, role: 'user', content: 'Question', parentMessageId: null },
          { id: 2, role: 'assistant', content: 'Answer', parentMessageId: 1 },
        ]}
        isStreaming={false}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
        threadsByMessageId={new Map([['2', [thread]]])}
        onOpenThread={onOpen}
        onDeleteThread={vi.fn(async () => {})}
      />,
    );

    const markers = container.querySelectorAll('[data-message-thread-marker]');
    expect(markers).toHaveLength(1);
    expect(
      markers[0].closest('[data-chat-message-id]')?.getAttribute('data-chat-message-id'),
    ).toBe('2');

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Tutor threads on this message' }));
    await user.click(screen.getByRole('button', { name: 'Open tutor thread: Why twice?' }));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ session_id: 't1' }));
  });
});
