import { fetch } from 'expo/fetch';

// Expo installs its UTF-8 decoder on the native runtime.
declare const TextDecoder: new () => { decode(bytes?: Uint8Array, options?: { stream: boolean }): string };

export type ModelConfig = { endpoint: string; model: string; key: string };
type Message = { role: 'user' | 'assistant'; content: string };

export function modelEndpoint(value: string) {
  const url = new URL(value.trim());
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
    throw new Error('请输入不含凭据、查询参数或片段的 HTTPS 地址。');
  }
  const path = url.pathname.replace(/\/+$/, '');
  return url.origin + (path.endsWith('/chat/completions') ? path : path + '/chat/completions');
}

export async function askModel(
  config: ModelConfig, messages: Message[], signal: AbortSignal, onText: (text: string) => void,
) {
  const response = await fetch(modelEndpoint(config.endpoint), {
    method: 'POST', redirect: 'error', credentials: 'omit', signal,
    headers: { Authorization: `Bearer ${config.key}`, 'Content-Type': 'application/json', Accept: 'text/event-stream, application/json' },
    body: JSON.stringify({ model: config.model, messages, stream: true }),
  });
  if (!response.ok) throw new Error(`模型服务返回 HTTP ${response.status}。`);
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    const payload = await response.json();
    const content: unknown = payload?.choices?.[0]?.message?.content;
    if (typeof content !== 'string' || !content.trim()) throw new Error('模型服务没有返回文本。');
    onText(content);
    return;
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error('模型服务没有返回消息流。');
  const decoder = new TextDecoder();
  let pending = '';
  let frame: string[] = [];
  let completed = false;
  let received = false;

  function readLine(line: string) {
    if (line.startsWith('data:')) frame.push(line.slice(5).trimStart());
    if (line.trim() || !frame.length) return;
    const data = frame.join('\n');
    frame = [];
    if (data === '[DONE]') {
      completed = true;
      return;
    }
    const payload = JSON.parse(data);
    if (payload.error) throw new Error('模型服务中断了回复。');
    const content: unknown = payload?.choices?.[0]?.delta?.content;
    if (typeof content === 'string' && content) {
      received = true;
      onText(content);
    }
    if (payload?.choices?.[0]?.finish_reason) completed = true;
  }

  try {
    while (!completed) {
      const { done, value } = await reader.read();
      pending += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const lines = pending.split(/\r?\n/);
      pending = lines.pop() ?? '';
      for (const line of lines) readLine(line);
      if (done) {
        readLine(pending);
        readLine('');
        break;
      }
    }
  } finally {
    reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  if (!completed || !received) throw new Error('回复未完整返回。');
}
