const test = require('node:test');
const assert = require('node:assert');
const { setTimeout: sleep } = require('node:timers/promises');
const { runAll } = require('../pool');

const soon = (promise) => Promise.race([promise, sleep(1500).then(() => { throw new Error('it never finished'); })]);

test('results are in the order of the tasks', async () => {
  const tasks = [30, 1, 15, 5].map((ms) => async () => { await sleep(ms); return ms; });
  assert.deepStrictEqual(await soon(runAll(tasks, 4)), [30, 1, 15, 5]);
  assert.deepStrictEqual(await soon(runAll(tasks, 2)), [30, 1, 15, 5]);
});
test('uses the whole limit, and no more', async () => {
  for (const limit of [1, 2, 5]) {
    let running = 0;
    let most = 0;
    await soon(runAll(Array.from({ length: 12 }, (_, i) => async () => {
      running += 1;
      most = Math.max(most, running);
      await sleep(1 + (i % 4));
      running -= 1;
    }), limit));
    assert.strictEqual(most, limit);
  }
});
test('no tasks', async () => assert.deepStrictEqual(await soon(runAll([], 3)), []));
test('plain values, also undefined', async () => {
  assert.deepStrictEqual(await soon(runAll([() => 1, () => undefined, async () => 3, () => null], 2)), [1, undefined, 3, null]);
});
test('many tasks that end at once', async () => {
  const tasks = Array.from({ length: 20000 }, (_, i) => () => i);
  assert.strictEqual((await soon(runAll(tasks, 3))).length, 20000);
});
for (const [how, fail] of [['throws', () => { throw new Error('first'); }], ['rejects', async () => { throw new Error('first'); }]]) {
  test(`a task that ${how}`, async () => {
    const started = [];
    let ended = false;
    const tasks = [
      async () => { started.push(0); await sleep(40); ended = true; },
      () => { started.push(1); return fail(); },
      async () => { started.push(2); },
      async () => { started.push(3); },
    ];
    await assert.rejects(soon(runAll(tasks, 2)), /first/);
    assert.ok(ended, 'it waits for what already runs');
    await sleep(20);
    assert.deepStrictEqual(started, [0, 1], 'nothing new is started');
  });
}
test('the first failure counts, whatever it is', async () => {
  await assert.rejects(soon(runAll([
    async () => { await sleep(30); throw new Error('second'); },
    async () => { await sleep(5); throw new Error('first'); }], 2)), /first/);
  let reason = 'none';
  await soon(runAll([async () => { throw undefined; }, async () => 1], 1)).catch((e) => { reason = e; });
  assert.strictEqual(reason, undefined);
});
test('a limit larger than needed', async () => assert.deepStrictEqual(await soon(runAll([async () => 1], 50)), [1]));
test('wrong limits', async () => {
  for (const limit of [0, -1, 1.5, NaN, undefined, '2']) {
    let started = false;
    await assert.rejects(async () => soon(runAll([async () => { started = true; }], limit)), RangeError, String(limit));
    assert.ok(!started);
  }
});
