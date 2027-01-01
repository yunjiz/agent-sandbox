'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { shipping } = require('../shipping.js');
const express = (total, country) => shipping({ total, country }, 'express');

test('prices', () => {
  for (const country of ['NL', 'BE', 'DE']) assert.strictEqual(express(1000, country), 1295);
  assert.strictEqual(express(1000, 'FR'), 2450);
});
test('never free, but cheaper for large orders', () => {
  assert.strictEqual(express(14999, 'NL'), 1295);
  assert.strictEqual(express(15000, 'NL'), 795);
  assert.strictEqual(express(15000, 'FR'), 1950);
});
test('not everywhere', () => assert.throws(() => express(1000, 'US')));
test('standard is as before', () => {
  assert.strictEqual(shipping({ total: 4999, country: 'US' }), 495);
  assert.strictEqual(shipping({ total: 5000, country: 'NL' }), 0);
});
