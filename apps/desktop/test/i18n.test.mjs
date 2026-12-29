import test from 'node:test';
import assert from 'node:assert/strict';
import { MESSAGES, resolveLanguage, translate } from '../src/i18n.mjs';

test('the shell starts in English and follows DeepTutor interface languages', () => {
  assert.equal(resolveLanguage(undefined), 'en');
  assert.equal(resolveLanguage('auto'), 'en');
  assert.equal(resolveLanguage('zh'), 'zh');
  assert.equal(resolveLanguage('zh-CN'), 'zh');
  assert.equal(translate('fr', 'retry'), 'Réessayer');
});

test('every language translates every shell string', () => {
  const keys = Object.keys(MESSAGES.en).sort();
  for (const [language, messages] of Object.entries(MESSAGES)) {
    assert.deepEqual(Object.keys(messages).sort(), keys, language);
  }
});

test('placeholders are filled and unknown ones are left visible', () => {
  assert.match(translate('en', 'workerExited', { code: 3 }), /\(3\)/);
  assert.match(translate('de', 'aboutDetail', { core: '1.7.0' }), /Kern 1\.7\.0\nBuild \{runtime\}/);
});


test('Portuguese shell follows the selected locale and retains formatted values', () => {
  assert.equal(resolveLanguage('pt-BR'), 'pt');
  assert.equal(translate('pt', 'retry'), 'Tentar novamente');
  assert.match(translate('pt', 'workerExited', { code: 3 }), /\(3\)/);
  for (const [key, value] of Object.entries(MESSAGES.en)) {
    const placeholders = (text) => [...text.matchAll(/\{[^}]+\}/g)].map(([token]) => token).sort();
    assert.deepEqual(placeholders(MESSAGES.pt[key]), placeholders(value), key);
  }
});

test('Turkish shell follows regional interface codes and formats runtime details', () => {
  assert.equal(resolveLanguage('tr-TR'), 'tr');
  assert.equal(resolveLanguage('tr_TR'), 'tr');
  assert.equal(translate('tr', 'retry'), 'Yeniden dene');
  assert.match(translate('tr', 'workerExited', { code: 3 }), /3/);
});

test('Traditional Chinese shell preserves zh-tw variants instead of collapsing to Simplified Chinese', () => {
  for (const raw of ['zh-tw', 'zh-TW', 'zh_TW', 'zh-Hant', 'zh-Hant-TW', 'zh-HK', 'zh-MO']) {
    assert.equal(resolveLanguage(raw), 'zh-tw', raw);
  }
  assert.equal(resolveLanguage('zh'), 'zh');
  assert.equal(resolveLanguage('zh-CN'), 'zh');
  assert.equal(translate('zh-tw', 'retry'), '重試');
  assert.equal(translate('zh-TW', 'preferences'), '偏好設定');
  assert.match(translate('zh-tw', 'workerExited', { code: 3 }), /3/);
  for (const [key, value] of Object.entries(MESSAGES.en)) {
    const placeholders = (text) => [...text.matchAll(/\{[^}]+\}/g)].map(([token]) => token).sort();
    assert.deepEqual(placeholders(MESSAGES['zh-tw'][key]), placeholders(value), key);
  }
});

test('Russian shell follows regional interface codes and keeps placeholders', () => {
  for (const raw of ['ru', 'ru-RU', 'ru_RU']) assert.equal(resolveLanguage(raw), 'ru', raw);
  assert.equal(translate('ru', 'retry'), MESSAGES.ru.retry);
  assert.notEqual(MESSAGES.ru.retry, MESSAGES.en.retry);
  for (const [key, value] of Object.entries(MESSAGES.en)) {
    const placeholders = (text) => [...text.matchAll(/\{[^}]+\}/g)].map(([token]) => token).sort();
    assert.deepEqual(placeholders(MESSAGES.ru[key]), placeholders(value), key);
  }
});

test('Spanish shell follows regional interface codes and retains formatted values', () => {
  assert.equal(resolveLanguage('es'), 'es');
  assert.equal(resolveLanguage('es-ES'), 'es');
  assert.equal(resolveLanguage('es_ES'), 'es');
  assert.equal(resolveLanguage('es-MX'), 'es');
  assert.equal(translate('es', 'retry'), 'Reintentar');
  assert.match(translate('es', 'workerExited', { code: 3 }), /\(3\)/);
  for (const [key, value] of Object.entries(MESSAGES.en)) {
    const placeholders = (text) => [...text.matchAll(/\{[^}]+\}/g)].map(([token]) => token).sort();
    assert.deepEqual(placeholders(MESSAGES.es[key]), placeholders(value), key);
  }
});
