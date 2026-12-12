const expoPreset = require('jest-expo/jest-preset');

module.exports = {
  preset: 'jest-expo',
  moduleDirectories: ['node_modules', '<rootDir>/node_modules'],
  moduleNameMapper: { '^@/(.*)$': '<rootDir>/../../web/$1' },
  // Transform the patched decoder and the ESM packages used by shared LaTeX normalization.
  transformIgnorePatterns: expoPreset.transformIgnorePatterns.map(pattern =>
    pattern.replace(
      '|standard-navigation)',
      '|standard-navigation|decode-uri-component|mdast-util-[^/]+|micromark[^/]*|decode-named-character-reference|devlop|unist-util-stringify-position|character-entities)',
    ),
  ),
};
