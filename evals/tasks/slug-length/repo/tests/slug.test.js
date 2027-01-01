const test = require('node:test');
const assert = require('node:assert');
const { slugify } = require('../slug');

test('words are joined by dashes', () => assert.strictEqual(slugify('Hello,  World!'), 'hello-world'));
test('accents are removed', () => assert.strictEqual(slugify('Crème Brûlée'), 'creme-brulee'));
test('nothing usable', () => assert.strictEqual(slugify('--- !'), ''));
