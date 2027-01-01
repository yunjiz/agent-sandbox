const test = require('node:test');
const assert = require('node:assert');
const { setTimeout: sleep } = require('node:timers/promises');
const { runAll } = require('../pool');

test('returns the results', async () => {
  assert.deepStrictEqual(await runAll([async () => 1, async () => 2], 1), [1, 2]);
});
test('keeps to the limit', async () => {
  let running = 0;
  let most = 0;
  await runAll(Array.from({ length: 10 }, () => async () => {
    running += 1;
    most = Math.max(most, running);
    await sleep(2);
    running -= 1;
  }), 3);
  assert.strictEqual(most, 3);
});
