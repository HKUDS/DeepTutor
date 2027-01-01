import assert from 'node:assert/strict';
import test from 'node:test';
import { browserOpenAction } from '../src/file-content.mjs';

test('a successful probe opens the file in the browser', () => {
  assert.equal(browserOpenAction(200), 'open');
  assert.equal(browserOpenAction(206), 'open');
});

test('sign-in answers send the browser to the login page', () => {
  assert.equal(browserOpenAction(401), 'login');
  assert.equal(browserOpenAction(302), 'login');
  assert.equal(browserOpenAction(307), 'login');
});

test('other answers are reported as an error', () => {
  assert.equal(browserOpenAction(304), 'error');
  assert.equal(browserOpenAction(403), 'error');
  assert.equal(browserOpenAction(404), 'error');
  assert.equal(browserOpenAction(500), 'error');
});
