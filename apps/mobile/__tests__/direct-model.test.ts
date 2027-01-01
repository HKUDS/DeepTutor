import { fetch } from 'expo/fetch';
import { askModel, modelEndpoint } from '../src/services/directModel';

jest.mock('expo/fetch', () => ({ fetch: jest.fn() }));

test('reads a split SSE completion and sends credentials only to the configured endpoint', async () => {
  const chunks = [
    'data: {"choices":[{"delta":{"content":"first"}}]}\r',
    '\n\r\ndata: {"choices":[{"delta":{"content":" second"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
  ];
  const reader = {
    read: jest.fn(async () => {
      const value = chunks.shift();
      return value === undefined ? { done: true } : { done: false, value: Uint8Array.from(value, character => character.charCodeAt(0)) };
    }),
    cancel: jest.fn(async () => {}),
    releaseLock: jest.fn(),
  };
  jest.mocked(fetch).mockResolvedValue({
    ok: true, headers: { get: () => 'text/event-stream' }, body: { getReader: () => reader },
  } as unknown as Awaited<ReturnType<typeof fetch>>);
  const onText = jest.fn();
  await askModel({ endpoint: 'https://model.example/v1', model: 'tutor', key: 'secret' },
    [{ role: 'user', content: 'hello' }], new AbortController().signal, onText);
  expect(onText.mock.calls).toEqual([['first'], [' second']]);
  expect(fetch).toHaveBeenCalledWith('https://model.example/v1/chat/completions',
    expect.objectContaining({ redirect: 'error', credentials: 'omit', headers: expect.objectContaining({ Authorization: 'Bearer secret' }) }));
  expect(reader.releaseLock).toHaveBeenCalled();
});

test.each(['http://model.example/v1', 'https://user@model.example/v1', 'https://model.example/v1?key=secret'])(
  'rejects insecure or credential-bearing endpoint %s', url => expect(() => modelEndpoint(url)).toThrow(),
);
