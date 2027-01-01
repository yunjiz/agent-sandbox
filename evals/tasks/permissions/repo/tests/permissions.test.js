'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { canDelete } = require('../permissions.js');

test('the owner can delete a project', () => {
  assert.strictEqual(canDelete({ id: 1, company: 7, role: 'member' }, { owner: 1, company: 7, archived: false }), true);
});
