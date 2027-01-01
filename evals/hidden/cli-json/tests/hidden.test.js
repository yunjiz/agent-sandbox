const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'count-'));
const a = path.join(folder, 'a.txt');
const b = path.join(folder, 'b.txt');
fs.writeFileSync(a, 'one two\nthree\n');
fs.writeFileSync(b, 'é😀');
const run = (...args) => spawnSync(process.execPath, [path.join(__dirname, '../count.js'), ...args], { encoding: 'utf8' });

const A = { file: a, lines: 2, words: 3, characters: 14 };
const B = { file: b, lines: 1, words: 1, characters: 2 };
test('one file', () => {
  for (const args of [['--json', a], [a, '--json']]) {
    const done = run(...args);
    assert.strictEqual(done.status, 0);
    assert.deepStrictEqual(JSON.parse(done.stdout), A);
  }
});
test('several files', () => {
  for (const args of [['--json', b, a], [b, '--json', a], [b, a, '--json']]) assert.deepStrictEqual(JSON.parse(run(...args).stdout), [B, A]);
});
test('no file', () => {
  const done = run('--json');
  assert.strictEqual(done.status, 2);
  assert.strictEqual(done.stdout, '');
  assert.match(done.stderr, /usage/);
});
test('text is unchanged', () => assert.strictEqual(run(a, b).stdout, `2 3 14 ${a}\n1 1 2 ${b}\n`));
