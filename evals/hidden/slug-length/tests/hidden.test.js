const test = require('node:test');
const assert = require('node:assert');
const { slugify } = require('../slug');

test('unchanged without a length', () => {
  assert.strictEqual(slugify('One two three four five six seven'), 'one-two-three-four-five-six-seven');
  assert.strictEqual(slugify('A b', undefined), 'a-b');
});
test('cuts between words', () => {
  assert.strictEqual(slugify('one two three', 9), 'one-two');
  assert.strictEqual(slugify('one two three', 12), 'one-two');
  assert.strictEqual(slugify('one two three', 13), 'one-two-three');
  assert.strictEqual(slugify('one two three', 7), 'one-two');
  assert.strictEqual(slugify('one two three', 8), 'one-two');
  assert.strictEqual(slugify('one two three', 6), 'one');
  assert.strictEqual(slugify('one two three', 3), 'one');
});
test('a first word that is too long', () => {
  assert.strictEqual(slugify('extraordinary day', 5), 'extra');
  assert.strictEqual(slugify('extraordinary', 5), 'extra');
  assert.strictEqual(slugify('ab cd', 1), 'a');
});
test('counts after cleaning up', () => assert.strictEqual(slugify('  Crème -- Brûlée!!', 12), 'creme-brulee'));
test('short and empty texts', () => {
  assert.strictEqual(slugify('hi', 100), 'hi');
  assert.strictEqual(slugify('!!', 3), '');
});
test('wrong lengths', () => {
  for (const wrong of [0, -1, 1.5, NaN, '5', null, Infinity]) assert.throws(() => slugify('one', wrong), RangeError, String(wrong));
});
