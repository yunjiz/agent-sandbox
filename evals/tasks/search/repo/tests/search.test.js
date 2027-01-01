const test = require('node:test');
const assert = require('node:assert');
const { search } = require('../search');

const contacts = [
  { name: 'Anna Smith', email: 'anna@example.com', phone: '+31 20 123 4567' },
  { name: 'Joanna Berg', email: 'jo@example.com', phone: '020-7654321' },
  { name: 'Zoë van Dijk', email: 'zoe@example.com', phone: '+44 7700 900123' },
];

test('part of a name', () => assert.deepStrictEqual(search(contacts, 'Smith'), [contacts[0]]));
test('no text', () => assert.deepStrictEqual(search(contacts, ''), contacts));
test('nobody', () => assert.deepStrictEqual(search(contacts, 'Miller'), []));
