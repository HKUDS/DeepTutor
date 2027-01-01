import AsyncStorage from '@react-native-async-storage/async-storage';
import { parsePlan, makePlan, PlanError } from '../src/services/pathPlan';
import { askModel } from '../src/services/directModel';
import { indexPages } from '../src/services/documentSearch';
import * as materials from '../src/services/studyDocument';
jest.mock('../src/services/directModel', () => ({ askModel: jest.fn() }));
jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
const config = {
  endpoint: 'https://example.org',
  key: 'unused',
  model: 'test',
};
const point = { name: '增长率', goal: '能从基期和现期计算增长率' };
const raw = (points: unknown[]) =>
  JSON.stringify({ name: '资料分析', lessons: [{ name: '基础', points }] });
afterEach(async () => {
  await AsyncStorage.clear();
  jest.restoreAllMocks();
  jest.clearAllMocks();
});
test('accepts fenced plans and discards model-supplied progress, credentials and identifiers', () => {
  expect(
    parsePlan(
      '~~~'.replace(/~/g, '\x60') +
        'json\n' +
        raw([
          { ...point, id: 'untrusted', mastered: true, reference: { page: 4 } },
        ]) +
        '\n\x60\x60\x60',
    ).lessons[0].points,
  ).toEqual([point]);
});
test.each([
  '{}',
  'broken',
  raw([]),
  raw([point, point]),
  raw([null]),
  raw([{ ...point, goal: '' }]),
  raw([{ ...point, name: 'a'.repeat(49) }]),
])('reject malformed plan %#', value =>
  expect(() => parsePlan(value)).toThrow(PlanError),
);
test('PDF analysis includes all text but only cited notes reach planning', async () => {
  const doc = { name: 'private.pdf', parent: 'secret' };
  const data = {
    doc,
    hash: 'hash',
    index: indexPages(['1. 计算增长率和基期', '2. 不相关内容']),
  };
  jest.spyOn(materials, 'readDocument').mockResolvedValue(data);
  jest
    .mocked(askModel)
    .mockImplementationOnce(async (_config, messages, _signal, delta) => {
      expect(messages[0].content).toContain('计算增长率和基期');
      expect(messages[0].content).toContain('不相关内容');
      expect(messages[0].content).not.toMatch(/private.pdf|secret/);
      delta(JSON.stringify({ notes: [{ source: 1, text: '增长率' }] }));
    })
    .mockImplementationOnce(async (_config, messages, _signal, delta) => {
      expect(messages[0].content).not.toContain('不相关内容');
      const result = raw([{ ...point, source: 1 }]);
      delta(result.slice(0, 10));
      delta(result.slice(10));
    });
  const plan = await makePlan(
    config,
    { topic: '增长率', material: doc },
    new AbortController().signal,
  );
  expect(plan.lessons[0].points[0].reference).toEqual(
    materials.citation(data, data.index.passages[0]),
  );
  for (const source of [undefined, 0, 2, '1'])
    expect(() =>
      parsePlan(raw([{ ...point, source }]), [
        materials.citation(data, data.index.passages[0]),
      ]),
    ).toThrow(PlanError);
});
test('empty or aborted plans never reach the provider', async () => {
  const c = new AbortController();
  await expect(makePlan(config, { topic: ' ' }, c.signal)).rejects.toThrow(
    PlanError,
  );
  c.abort();
  await expect(makePlan(config, { topic: '主题' }, c.signal)).rejects.toThrow();
  expect(askModel).not.toHaveBeenCalled();
});

function fixture(count: number) {
  const doc = { name: 'book.pdf', parent: 'private' };
  const index = indexPages(
    Array.from({ length: count }, (_, i) => '教材第' + (i + 1) + '页'),
  );
  index.passages.forEach((p, i) => {
    p.section = '章节' + i;
  });
  const data = { doc, hash: 'original', index };
  jest.spyOn(materials, 'readDocument').mockResolvedValue(data);
  const confirm = jest.fn(async (_estimate: unknown) => true);
  const run = (topic = '', controller = new AbortController()) =>
    makePlan(config, { topic, material: doc }, controller.signal, { confirm });
  const seen: number[] = [];
  const provider = jest.mocked(askModel);
  const reply: typeof askModel = async (_config, messages, _signal, delta) => {
    const msg = messages[0].content;
    if (msg.includes('lessons')) {
      expect(msg).toContain('要点' + count);
      delta(
        raw([
          {
            ...point,
            source: JSON.parse(msg.slice(msg.indexOf('{"topic"'))).excerpts
              .length,
          },
        ]),
      );
      return;
    }
    const input = JSON.parse(msg.split('\n').pop()!);
    const source = input.passages?.[0].source ?? input[input.length - 1].source;
    if (input.passages) seen.push(source);
    delta(JSON.stringify({ notes: [{ source, text: '要点' + source }] }));
  };
  provider.mockImplementation(reply);
  return { provider, run, confirm, data, seen, reply };
}
test('recursive analysis reaches the last page and reuses cached summaries for another topic', async () => {
  const { run, confirm, seen, provider, data } = fixture(21);
  const plan = await run();
  expect(seen).toEqual(Array.from({ length: 21 }, (_, i) => i + 1));
  expect(plan.lessons[0].points[0].reference?.page).toBe(21);
  expect(confirm).toHaveBeenCalledWith({
    batches: 21,
    cached: 0,
    requests: 24,
  });
  provider.mockClear();
  await run('另一个主题');
  expect(provider).toHaveBeenCalledTimes(1);
  expect(confirm).toHaveBeenLastCalledWith({
    batches: 21,
    cached: 23,
    requests: 1,
  });
  data.hash = 'updated';
  await run();
  expect(seen).toHaveLength(42);
});
test('failed batches resume; invalid source cannot escape its chapter', async () => {
  const { run, provider, reply, seen } = fixture(2);
  provider
    .mockImplementationOnce(reply)
    .mockRejectedValueOnce(new Error('offline'));
  await expect(run()).rejects.toThrow('offline');
  provider.mockImplementationOnce(async (_c, _m, _s, delta) =>
    delta('{"notes":[{"source":1,"text":"跨章"}]}'),
  );
  await expect(run()).rejects.toThrow(PlanError);
  await run();
  expect(seen).toEqual([1, 2]);
});
test('declining full document sharing makes no requests; stopping prevents later batches', async () => {
  const { run, provider, confirm, reply } = fixture(3);
  confirm.mockResolvedValueOnce(false);
  await expect(run()).rejects.toThrow();
  expect(provider).not.toHaveBeenCalled();
  const controller = new AbortController();
  provider.mockImplementationOnce(async (...args) => {
    await reply(...args);
    controller.abort();
  });
  await expect(run('', controller)).rejects.toThrow();
  expect(provider).toHaveBeenCalledTimes(1);
  expect(await AsyncStorage.getAllKeys()).toHaveLength(0);
});
