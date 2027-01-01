'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { shipping } = require('../shipping.js');

test('small orders pay for standard shipping', () => assert.strictEqual(shipping({ total: 4999, country: 'NL' }), 495));
test('large orders do not', () => assert.strictEqual(shipping({ total: 5000, country: 'NL' }), 0));
test('unknown method', () => assert.throws(() => shipping({ total: 1, country: 'NL' }, 'drone')));
