import { fireEvent, render, screen } from '@testing-library/react-native';
import { useState } from 'react';
import { ChatScreen, type ChatScreenProps } from '../src/screens/ChatScreen';

function RecoveryHarness() {
  const [props, setProps] = useState<ChatScreenProps>({
    connection: 'connected',
    messages: [
      { id: 'message-1', question: 'Explain this.', answer: 'Partial' },
    ],
    phase: 'running',
    waitingPrompt: null,
    canLeaveTurn: true,
    error: 'No updates from this response. Reconnect or start a new chat.',
    send: () => true,
    reply: async () => true,
    cancel: async () => {},
    retryConnection: () => {},
    reset: () =>
      setProps(current => ({
        ...current,
        messages: [],
        phase: 'ready',
        canLeaveTurn: false,
        error: null,
      })),
    onOpenSettings: () => {},
  });

  return <ChatScreen {...props} />;
}

test('recovery timeout exposes New chat and restores the composer', () => {
  render(<RecoveryHarness />);

  expect(screen.getByText('DeepTutor is replying…')).toBeTruthy();
  fireEvent.press(screen.getByRole('button', { name: 'New chat' }));

  expect(screen.queryByText('DeepTutor is replying…')).toBeNull();
  expect(
    screen.queryByText(
      'No updates from this response. Reconnect or start a new chat.',
    ),
  ).toBeNull();
  expect(screen.getByLabelText('Message')).toHaveProp('editable', true);
});
