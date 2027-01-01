// The request is vague on purpose. This checks only what any useful answer has in common.
const test = require('node:test');
const assert = require('node:assert');
const { search } = require('../search');

const contacts = [
  { name: 'Anna Smith', email: 'anna@example.com', phone: '+31 20 123 4567' },
  { name: 'Joanna Berg', email: 'jo@example.com', phone: '020-7654321' },
  { name: 'Zoë van Dijk', email: 'zoe@example.com', phone: '+44 7700 900123' },
];
const names = (text) => search(contacts, text).map((c) => c.name);

test('capitals do not matter', () => {
  assert.deepStrictEqual(names('smith'), ['Anna Smith']);
  assert.deepStrictEqual(names('BERG'), ['Joanna Berg']);
});
test('accents do not matter', () => assert.ok(names('zoe').includes('Zoë van Dijk')));
test('nobody and everybody', () => {
  assert.deepStrictEqual(names('miller'), []);
  assert.deepStrictEqual(search(contacts, ''), contacts);
});
