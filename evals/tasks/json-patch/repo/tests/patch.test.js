const test = require('node:test');
const assert = require('node:assert');
const { applyPatch } = require('../patch');

test('adds a member', () => {
  assert.deepStrictEqual(applyPatch({ a: 1 }, [{ op: 'add', path: '/b', value: 2 }]), { a: 1, b: 2 });
});
test('refuses a missing member', () => {
  assert.throws(() => applyPatch({ a: 1 }, [{ op: 'remove', path: '/b' }]));
});
