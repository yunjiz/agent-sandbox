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

test('prints one line per file', () => {
  assert.strictEqual(run(a, b).stdout, `2 3 14 ${a}\n1 1 2 ${b}\n`);
});
test('needs a file', () => assert.strictEqual(run().status, 2));
