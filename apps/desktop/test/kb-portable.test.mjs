import assert from 'node:assert/strict';
import test from 'node:test';
import { inspectLog } from '../platforms/windows-x64/smoke-kb-portable.mjs';

const boot = [
  'INFO:     Started server process [10624]',
  'INFO:     Uvicorn running on http://127.0.0.1:50772 (Press CTRL+C to quit)',
  '- Local:         http://127.0.0.1:18802',
].join('\r\n');

test('portable KB check uses the actual core PID and assigned ports', () => {
  assert.deepEqual(inspectLog(boot), {
    pid: 10624, backend: 'http://127.0.0.1:50772', frontend: 'http://127.0.0.1:18802',
  });
});

test('a later HTTP 200 cannot mask a missed watchdog probe or a core restart', () => {
  const ok = 'INFO:     127.0.0.1:62196 - "GET /health/ready HTTP/1.1" 200 OK';
  const failure = '[desktop] Core health probe failed; recovery wait 0/90 seconds.';
  assert.throws(() => inspectLog([boot, ok, failure, ok].join('\n')), /watchdog/);
  assert.throws(() => inspectLog([boot, boot.replace('10624', '7268'), ok].join('\n')), /restarted/);
});
