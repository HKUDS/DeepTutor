import assert from 'node:assert/strict';
import test from 'node:test';
import { planRequestHeaders, planRequestDecision } from '../src/chatgpt-plan-request.mjs';

const frontendURL = 'http://127.0.0.1:18802';
const frame = { url: frontendURL + '/settings' };
const context = { sessionToken: 'fixture', frontendURL, contentsId: 1, mainFrame: frame };
const header = 'x-deeptutor-desktop-session';
const request = {
  url: frontendURL + '/api/settings/providers/chatgpt-plan/status',
  webContentsId: 1, frame, initiatorOrigin: frontendURL,
  resourceType: 'xhr', method: 'GET', requestHeaders: {},
};

test('only the Desktop view receives the plan authentication header', () => {
  assert.deepEqual(planRequestHeaders(request, context), { [header]: 'fixture' });
  const socket = {
    ...request, url: 'ws://127.0.0.1:18802/ws?dt_workspace=',
    frame: null, resourceType: 'webSocket', requestHeaders: { Origin: frontendURL },
  };
  assert.equal(planRequestHeaders(socket, context)[header], 'fixture');
  for (const changed of [
    { webContentsId: 2 },
    { frame: { url: frame.url } },
    { initiatorOrigin: 'https://example.test' },
    { url: 'https://example.test/api/settings/providers/chatgpt-plan/status' },
    { url: frontendURL + '/api/settings' },
    { method: 'OPTIONS' },
  ]) {
    const supplied = { 'X-DeepTutor-Desktop-Session': 'untrusted', Accept: 'application/json' };
    assert.deepEqual(
      planRequestHeaders({ ...request, ...changed, requestHeaders: supplied }, context),
      { Accept: 'application/json' },
    );
  }
});

test('plan authentication is scoped to the mounted frontend, including during startup', () => {
  const supplied = { 'X-DeepTutor-Desktop-Session': 'untrusted' };
  const details = { ...request, requestHeaders: supplied };
  assert.deepEqual(planRequestHeaders(details, { ...context, frontendURL: undefined }), {});
  assert.deepEqual(planRequestHeaders(details, context), { [header]: 'fixture' });
  assert.deepEqual(planRequestHeaders(details, { ...context, sessionToken: undefined }), {});
});


test('readiness suspension pauses Plan requests and allows normal reconnect after recovery', () => {
  const socket = {
    ...request, url: 'ws://127.0.0.1:18802/ws?dt_workspace=',
    frame: null, resourceType: 'webSocket', requestHeaders: { Origin: frontendURL },
  };
  assert.deepEqual(planRequestDecision(request, context, false), { requestHeaders: {} });
  assert.deepEqual(planRequestDecision(socket, context, false), { cancel: true });
  assert.equal(planRequestDecision(socket, context, true).requestHeaders[header], 'fixture');
  assert.deepEqual(planRequestDecision(socket, { ...context, frontendURL: undefined }, false), {});
});

test('explicit Plan search settings and previews require the authenticated desktop view', () => {
  for (const action of ['web-search', 'search-preview']) {
    const details = { ...request, method: 'POST', url: `${frontendURL}/api/settings/providers/chatgpt-plan/${action}` };
    assert.equal(planRequestHeaders(details, context)[header], 'fixture');
    assert.equal(planRequestHeaders({ ...details, webContentsId: 2 }, context), undefined);
    assert.deepEqual(planRequestDecision(details, context, false), { requestHeaders: {} });
  }
  assert.equal(planRequestHeaders({ ...request, method: 'POST', url: `${frontendURL}/api/settings/providers/chatgpt-plan/other` }, context), undefined);
});

test('only explicit reading actions receive Desktop Plan authentication', () => {
  for (const suffix of ['translation/actions/translate_en', 'translation/actions/translate_zh', 'vocabulary/actions/explain', 'quiz/actions/start', 'guided_learning/actions/guide']) {
    const details = { ...request, method: 'POST', url: `${frontendURL}/api/reading/materials/fixture/extensions/${suffix}` };
    assert.equal(planRequestHeaders(details, context)[header], 'fixture');
    assert.equal(planRequestHeaders({ ...details, webContentsId: 2 }, context), undefined);
    assert.deepEqual(planRequestDecision(details, context, false), { requestHeaders: {} });
  }
  for (const suffix of ['custom/actions/run', 'quiz/answers', 'translation/actions/automatic']) {
    assert.equal(planRequestHeaders({ ...request, method: 'POST', url: `${frontendURL}/api/reading/materials/fixture/extensions/${suffix}` }, context), undefined);
  }
});
