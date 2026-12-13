import {
  bananas,
  correct,
  parsePaper,
  stats,
  submit,
  type Paper,
} from '../src/services/localPractice';

jest.mock('expo/fetch', () => ({ fetch: jest.fn() }));
jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const q = {
  type: 'single' as const,
  stem: '1+1',
  options: ['1', '2'],
  answer: ['B'],
  explanation: '2',
};

function paper(total: number, right: number, day: number): Paper {
  return {
    topic: { id: 'x', name: 'math' },
    id: String(day),
    questions: Array(total).fill(q),
    responses: Array.from({ length: total }, (_, i) => [i < right ? 'B' : 'A']),
    finished: new Date(2025, 5, day).getTime(),
  };
}

test('rejects duplicates, invalid answers, counts and incomplete generations', () => {
  for (const rows of [
    [q, q],
    [{ ...q, answer: ['C'] }],
    [{ ...q, options: ['1', '1'] }],
    [{ ...q, answer: ['B', 'A'] }],
    [],
  ])
    expect(() => parsePaper(JSON.stringify(rows), rows.length)).toThrow();
  expect(() => parsePaper(JSON.stringify([q]), 2)).toThrow();
  expect(() => submit(paper(1, 1, 1), ['A'])).toThrow();
  expect(
    correct({ ...q, type: 'blank', options: [], answer: ['6', 'six'] }, [
      ' ６ ',
    ]),
  ).toBe(true);
});

test('computes paper accuracy and 5-banana rating from the last three completed sets', () => {
  const all = [
    paper(10, 10, 1),
    paper(1, 1, 2),
    paper(1, 1, 3),
    paper(8, 2, 4),
    { ...paper(5, 5, 5), finished: null },
  ];
  expect(bananas(all, 'x')).toBe(1);
  expect(bananas(all, 'y')).toBeNull();
  expect(stats(all)).toEqual({ total: 20, right: 14, accuracy: '70%' });
  for (const [i, n] of [0, 7, 10, 12, 14, 17].entries())
    expect(bananas([paper(20, n, 1)], 'x')).toBe(i);
});
