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
afterEach(() => {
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
test('PDF excerpts are bounded and references resolved locally', async () => {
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
      expect(messages[0].content).not.toMatch(/不相关内容|private.pdf|secret/);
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
