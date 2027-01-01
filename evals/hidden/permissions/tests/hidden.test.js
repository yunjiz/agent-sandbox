'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { canDelete } = require('../permissions.js');
const can = (role, { id = 2, company = 7, archived = false } = {}) => canDelete({ id, company, role }, { owner: 1, company: 7, archived });

test('owner', () => assert.strictEqual(can('member', { id: 1 }), true));
test('owner who moved to another company', () => assert.strictEqual(can('member', { id: 1, company: 8 }), false));
test('others', () => {
  assert.strictEqual(can('member'), false);
  assert.strictEqual(can('manager'), false);
});
test('admins', () => {
  assert.strictEqual(can('admin'), true);
  assert.strictEqual(can('admin', { company: 8 }), false);
});
test('archived', () => {
  assert.strictEqual(can('member', { id: 1, archived: true }), false);
  assert.strictEqual(can('manager', { archived: true }), false);
  assert.strictEqual(can('admin', { archived: true }), true);
});
