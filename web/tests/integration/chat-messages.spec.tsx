import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ChatMessageList } from '@/features/chat/messages'
import type { StreamEvent } from '@/features/chat/model/protocol'
import type { SessionSummary } from '@/lib/session-api'
import { initI18n } from '@/i18n/init'
import { holdResearch, offerWithdrawal, onResearchInquiry, resetResearchHolds } from '@/lib/research-submissions'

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

  it('deletes the hidden question for A2 and hides Retry when its prompt is empty', async () => {
    const user = userEvent.setup()
    const deleteTurn = vi.fn(async () => ({ detachedThreadIds: [], deletedMessageIds: [3, 4] }))
    const retry = vi.fn()
    const { container } = render(
      <ChatMessageList
        messages={[
          { id: 1, role: 'user', content: 'Q1', parentMessageId: null },
          { id: 2, role: 'assistant', content: 'A1', parentMessageId: 1 },
          { id: 3, role: 'user', content: '', parentMessageId: 2, hiddenFromTranscript: true },
          { id: 4, role: 'assistant', content: 'A2', parentMessageId: 3 },
        ]}
        isStreaming={false}
        onDeleteTurn={deleteTurn}
        onRetryTurn={retry}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )

    expect(container.querySelector('[data-chat-message-id="3"]')).toBeNull()
    const reply = within(screen.getByText('A2').closest('[data-chat-message-id="4"]') as HTMLElement)
    await user.click(reply.getByRole('button', { name: 'Delete' }))
    await user.click(reply.getByRole('button', { name: 'Delete' }))
    expect(deleteTurn).toHaveBeenCalledExactlyOnceWith(3)
    expect(reply.queryByRole('button', { name: /^(Retry|Regenerate|Resend)$/ })).toBeNull()
    expect(retry).not.toHaveBeenCalled()
  })

  it('keeps a failed delete confirmation focused and allows one retry', async () => {
    const user = userEvent.setup()
    const empty = { detachedThreadIds: [], deletedMessageIds: [] }
    let finish!: (result: typeof empty) => void
    const deleteTurn = vi.fn()
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ detachedThreadIds: [], deletedMessageIds: [1, 2] })
    render(<ChatMessageList
      messages={[
        { id: 1, role: 'user', content: 'Question', parentMessageId: null },
        { id: 2, role: 'assistant', content: 'Answer', parentMessageId: 1 },
      ]}
      isStreaming={false}
      onDeleteTurn={deleteTurn}
      onCopyAssistantMessage={vi.fn()}
      onRegenerateMessage={vi.fn()}
    />)
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    const confirm = screen.getByRole('button', { name: 'Delete' })
    await user.dblClick(confirm)
    expect(deleteTurn).toHaveBeenCalledTimes(1)
    expect(confirm).toHaveFocus()
    await act(async () => finish(empty))
    const retry = screen.getByRole('button', { name: 'Try again' })
    expect(retry).toHaveFocus()
    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't confirm the deletion")
    expect(screen.getByText('Answer')).toBeVisible()
    await user.click(retry)
    expect(deleteTurn).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it.each([
    ['the reply parent id resolves to multiple rows',
      { id: '3', role: 'user', content: 'Duplicate question', parentMessageId: 2 }],
    ['the hidden question has multiple replies',
      { id: 5, role: 'assistant', content: 'Alternative A2', parentMessageId: 3 }],
  ] as const)('hides turn actions when %s', (_reason, extraMessage) => {
    const { container } = render(
      <ChatMessageList
        messages={[
          { id: 1, role: 'user', content: 'Q1', parentMessageId: null },
          { id: 2, role: 'assistant', content: 'A1', parentMessageId: 1 },
          { id: 3, role: 'user', content: '', parentMessageId: 2, hiddenFromTranscript: true },
          extraMessage,
          { id: 4, role: 'assistant', content: 'A2', parentMessageId: 3 },
        ]}
        selectedBranches={{ '3': 4 }}
        isStreaming={false}
        onDeleteTurn={vi.fn()}
        onRetryTurn={vi.fn()}
        onCopyAssistantMessage={vi.fn()}
        onRegenerateMessage={vi.fn()}
      />,
    )

    const reply = within(container.querySelector('[data-chat-message-id="4"]') as HTMLElement)
    expect(reply.getByText('A2')).toBeVisible()
    expect(reply.queryByRole('button', { name: /^(Delete|Retry|Regenerate|Resend)$/ })).toBeNull()
  })

  it('retries the nearest user on the selected branch across grounding and consecutive assistant rows', async () => {
    const retry = vi.fn()
    const chosen = { id: 3, role: 'user' as const, content: 'Chosen question', parentMessageId: 2 }
    render(
      <ChatMessageList
        messages={[
          { id: 1, role: 'user', content: 'Earlier question', parentMessageId: null },
          { id: 2, role: 'assistant', content: 'Earlier answer', parentMessageId: 1 },
          chosen,
          { id: 4, role: 'user', content: 'Sibling question', parentMessageId: 2 },
          { id: 5, role: 'system', content: 'Grounding', parentMessageId: 3, hiddenFromTranscript: true },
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
      onDeleteTurn={async () => ({ detachedThreadIds: [], deletedMessageIds: [] })}
    />);
    expect(screen.getByText(expected)).toBeVisible();
    if (status === 'cancelled') expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('provider failure card', () => {
  const failed = (metadata: Record<string, unknown>) => [
    { id: 1, role: 'user' as const, content: 'hi', parentMessageId: null,
      requestSnapshot: { content: 'hi', enabledTools: [], knowledgeBases: [], language: 'en' } },
    { id: 2, role: 'assistant' as const, content: '', parentMessageId: 1, events: [{
      type: 'error', source: 'chat', stage: '', content: 'qwen refused this request.', timestamp: 0,
      metadata: { turn_terminal: true, status: 'failed', ...metadata },
    }] as StreamEvent[] },
  ];

  it('offers another model beside Resend and keeps the diagnostics folded', async () => {
    const changeModel = vi.fn();
    render(<ChatMessageList messages={failed({
        error_code: 'provider_request_rejected', retryable: false,
        provider_failure: { provider: 'deeptutor', model: 'qwen', http_status: 400,
          code: 'invalid_request', request_id: 'req-1' },
      })} isStreaming={false} canResendLastTurn onResendLastTurn={vi.fn()} onChangeModel={changeModel}
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()} />);

    const card = within(screen.getByRole('alert'));
    expect(card.getByText('deeptutor · qwen · HTTP 400 · invalid_request · req-1')).not.toBeVisible();
    expect(card.getByRole('button', { name: 'Resend' })).toBeVisible();
    await userEvent.setup().click(card.getByRole('button', { name: 'Change model' }));
    expect(changeModel).toHaveBeenCalledOnce();
  });

  it('does not suggest another model for a failure that is not the provider’s', () => {
    render(<ChatMessageList messages={failed({})} isStreaming={false} onChangeModel={vi.fn()}
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Change model' })).toBeNull();
    expect(screen.queryByText('Details')).toBeNull();
  });
});

describe('unsent message recovery actions', () => {
  const pending = [
    { id: -1, role: 'user' as const, content: 'same outline request', parentMessageId: null, failedSubmission: true },
    { id: -2, role: 'user' as const, content: 'same outline request', parentMessageId: -1, failedSubmission: true },
  ];

  it('does not call a message unsent when the server may have it', () => {
    render(<ChatMessageList messages={[{ ...pending[0], failedSubmissionUnconfirmed: true }]} isStreaming={false}
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()}
      onRetryFailedSubmission={vi.fn(async () => true)} />);
    expect(screen.getByText('Not confirmed')).toBeVisible();
    expect(screen.queryByText('Not sent')).toBeNull();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
  });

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

describe('research outline after Start Research', () => {
  it('offers a lost run only another look, for this conversation', async () => {
    const recheck = vi.fn(async () => undefined);
    const stop = onResearchInquiry(recheck);
    holdResearch('s-lost', '2', 'unended');
    render(<ChatMessageList sessionId="s-lost" messages={[question, outline]} isStreaming={false}
      onConfirmOutline={start} onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()} />);
    const button = await screen.findByRole('button', { name: 'Check again' });
    expect(screen.queryByRole('button', { name: /Start Research|Retry Research|Edit outline anyway/ })).toBeNull();
    await userEvent.setup().click(button);
    expect(recheck).toHaveBeenCalledWith('recheck', 's-lost', '2');
    expect(screen.queryByRole('button', { name: 'Withdraw if not started' })).toBeNull();
    stop();
    act(() => resetResearchHolds());
  });

  it('offers to withdraw a start only where the server can', async () => {
    const inquire = vi.fn(async () => undefined);
    const stop = onResearchInquiry(inquire);
    holdResearch('s-doubt', '2', 'unconfirmed');
    render(<ChatMessageList sessionId="s-doubt" messages={[question, outline]} isStreaming={false}
      onConfirmOutline={start} onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()} />);
    await screen.findByRole('button', { name: 'Check again' });
    expect(screen.queryByRole('button', { name: 'Withdraw if not started' })).toBeNull();

    act(() => offerWithdrawal('s-doubt', '2', true));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Withdraw if not started' }));
    expect(inquire).toHaveBeenCalledWith('withdraw', 's-doubt', '2');
    // An answer is not a verdict: only the settled hold gives the outline back.
    expect(screen.queryByRole('button', { name: 'Retry Research' })).toBeNull();
    act(() => holdResearch('s-doubt', '2', 'failed'));
    expect(screen.getByRole('button', { name: 'Retry Research' })).toBeInTheDocument();
    stop();
    act(() => resetResearchHolds());
  });

  const question = { id: 1, role: 'user' as const, content: 'Research this', capability: 'deep_research',
    parentMessageId: null,
    requestSnapshot: { content: 'Research this', enabledTools: [], knowledgeBases: [], language: 'en' } };
  const outline = { id: 2, role: 'assistant' as const, capability: 'deep_research', content: 'Outline text',
    parentMessageId: 1,
    events: [{ type: 'result' as const, source: 'deep_research', stage: 'decomposing', content: '', timestamp: 1,
      metadata: { outline_preview: true, topic: 'Topic', sub_topics: [{ title: 'First', overview: '' }] } }] };
  const lost = (id: number, content: string, metadata = {}) => ({
    id, role: 'assistant' as const, capability: 'deep_research', content: '', parentMessageId: id === -1 ? 2 : id + 1,
    events: [{ type: 'error' as const, source: 'transport', stage: '', content, timestamp: 1,
      metadata: { turn_terminal: true, status: 'failed', retryable: true, ...metadata } }],
  });
  const starting = (id: number) => ({ ...lost(id, ''), events: [] });
  const start = vi.fn();
  const list = (runs: ReturnType<typeof lost>[], isStreaming = false) => (
    <ChatMessageList messages={[question, outline, ...runs]} isStreaming={isStreaming}
      canResendLastTurn={!isStreaming} onResendLastTurn={vi.fn()} onRetryTurn={vi.fn()} onConfirmOutline={start}
      onCopyAssistantMessage={vi.fn()} onRegenerateMessage={vi.fn()} />
  );

  it('gives a refused outline back with its edits, and no second way to retry', async () => {
    start.mockClear();
    const user = userEvent.setup();
    const view = render(list([]));
    const title = await screen.findByDisplayValue('First');
    await user.clear(title);
    await user.type(title, 'Mine');
    await user.click(screen.getByRole('button', { name: 'Start Research' }));
    view.rerender(list([starting(-1)], true));
    expect(screen.queryByRole('button', { name: /Start Research|Retry Research/ })).toBeNull();

    view.rerender(list([lost(-1, 'Refused once')]));
    expect(screen.getByDisplayValue('Mine')).toBeInTheDocument();
    expect(screen.getByText('Refused once')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Resend' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Retry Research' }));
    expect(start).toHaveBeenCalledTimes(2);
    view.rerender(list([lost(-1, 'Refused once'), starting(-2)], true));
    expect(screen.queryByRole('button', { name: 'Retry Research' })).toBeNull();
    // Refused again: unlocked again, and only the latest reason is shown.
    view.rerender(list([lost(-1, 'Refused once'), lost(-2, 'Refused twice')]));
    expect(screen.getByRole('button', { name: 'Retry Research' })).toBeEnabled();
    expect(screen.queryByText('Refused once')).toBeNull();
    expect(screen.getByText('Refused twice')).toBeVisible();
  });

  it('keeps a start the server never answered locked and unrepeated', async () => {
    start.mockClear();
    const user = userEvent.setup();
    const view = render(list([]));
    await user.click(await screen.findByRole('button', { name: 'Start Research' }));
    view.rerender(list([lost(-1, 'It may still be running.', { unconfirmed: true })]));
    expect(screen.getByText('Not confirmed')).toBeInTheDocument();
    expect(screen.queryByText(/Research failed/)).toBeNull();
    expect(screen.queryByRole('button', { name: /^(Start Research|Retry Research|Resend|Retry)$/ })).toBeNull();
    expect(start).toHaveBeenCalledTimes(1);

    // Reconnected: the server says it is running after all.
    const running = { ...starting(-1), id: 3, parentMessageId: 2, events: [
      { type: 'stage_start' as const, source: 'deep_research', stage: 'researching', content: '', timestamp: 2, metadata: {} },
    ] };
    view.rerender(list([running as unknown as ReturnType<typeof lost>], true));
    expect(screen.queryByText('Not confirmed')).toBeNull();
    expect(screen.queryByRole('button', { name: /^(Start Research|Retry Research|Edit outline anyway)$/ })).toBeNull();
    expect(start).toHaveBeenCalledTimes(1);
  });
});
