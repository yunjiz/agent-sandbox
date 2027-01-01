const test = require('node:test');
const assert = require('node:assert');
const { applyPatch } = require('../patch');

const works = (name, before, patch, after) => test(name, () => assert.deepStrictEqual(applyPatch(before, patch), after));
const fails = (name, before, patch) => test(name, () => assert.throws(() => applyPatch(before, patch), Error));

works('add to an array', { a: ['x', 'z'] }, [{ op: 'add', path: '/a/1', value: 'y' }], { a: ['x', 'y', 'z'] });
works('add at the end by number', { a: ['x'] }, [{ op: 'add', path: '/a/1', value: 'y' }], { a: ['x', 'y'] });
works('add at the end by dash', { a: ['x'] }, [{ op: 'add', path: '/a/-', value: ['y'] }], { a: ['x', ['y']] });
works('add replaces a member', { a: 1 }, [{ op: 'add', path: '/a', value: null }], { a: null });
works('add replaces the whole document', { a: 1 }, [{ op: 'add', path: '', value: [1] }], [1]);
works('replace the whole document', [1], [{ op: 'replace', path: '', value: 'x' }], 'x');
works('replace in an array', [1, 2], [{ op: 'replace', path: '/0', value: 9 }], [9, 2]);
works('remove from an array', [1, 2, 3], [{ op: 'remove', path: '/1' }], [1, 3]);
works('move between places', { a: { b: 1 }, c: {} }, [{ op: 'move', from: '/a/b', path: '/c/d' }], { a: {}, c: { d: 1 } });
works('move within an array', ['a', 'b', 'c', 'd'], [{ op: 'move', from: '/1', path: '/3' }], ['a', 'c', 'd', 'b']);
works('move to the same place', { a: 1 }, [{ op: 'move', from: '/a', path: '/a' }], { a: 1 });
works('move to a longer name', { a: 1 }, [{ op: 'move', from: '/a', path: '/ab' }], { ab: 1 });
works('copy', { a: { b: 1 } }, [{ op: 'copy', from: '/a', path: '/c' }, { op: 'add', path: '/c/b', value: 2 }], { a: { b: 1 }, c: { b: 2 } });
works('escaped names', { 'a/b': 1, 'm~n': 2, '~1': 3 }, [
  { op: 'remove', path: '/a~1b' }, { op: 'remove', path: '/m~0n' }, { op: 'test', path: '/~01', value: 3 }], { '~1': 3 });
works('empty names', { '': 1 }, [{ op: 'replace', path: '/', value: 2 }], { '': 2 });
works('numbers are names in objects', { a: {} }, [{ op: 'add', path: '/a/01', value: 1 }, { op: 'add', path: '/a/-', value: 2 }], { a: { '01': 1, '-': 2 } });
works('test ignores the order of members', { a: { x: 1, y: [1, { z: null }] } }, [{ op: 'test', path: '/a', value: { y: [1, { z: null }], x: 1 } }], { a: { x: 1, y: [1, { z: null }] } });
works('unknown keys are ignored', { a: 1 }, [{ op: 'add', path: '/b', value: 2, xyz: 3 }], { a: 1, b: 2 });
works('no operations', { a: 1 }, [], { a: 1 });

fails('test finds a difference', { a: 1 }, [{ op: 'test', path: '/a', value: '1' }]);
fails('test tells null from missing', { a: { b: null } }, [{ op: 'test', path: '/a', value: {} }]);
fails('test tells an array from an object', { a: [] }, [{ op: 'test', path: '/a', value: {} }]);
fails('test looks at the length', { a: [1, 2] }, [{ op: 'test', path: '/a', value: [1] }]);
fails('test needs an existing place', { a: 1 }, [{ op: 'test', path: '/b', value: null }]);
fails('add needs a parent', { a: 1 }, [{ op: 'add', path: '/b/c', value: 1 }]);
fails('add into a text', { a: 'x' }, [{ op: 'add', path: '/a/b', value: 1 }]);
fails('add beyond the end', [1], [{ op: 'add', path: '/2', value: 1 }]);
fails('replace needs an existing member', { a: 1 }, [{ op: 'replace', path: '/b', value: 1 }]);
fails('replace after the end', [1], [{ op: 'replace', path: '/1', value: 1 }]);
fails('remove by dash', [1], [{ op: 'remove', path: '/-' }]);
for (const index of ['01', '-1', '1.0', '1e0', ' 1', '', 'x', 'length']) fails(`array index "${index}"`, [1, 2, 3], [{ op: 'replace', path: `/${index}`, value: 1 }]);
fails('inherited names do not exist', {}, [{ op: 'copy', from: '/toString', path: '/a' }]);
fails('inherited names cannot be removed', {}, [{ op: 'remove', path: '/constructor' }]);
fails('move into itself', { a: { b: {} } }, [{ op: 'move', from: '/a', path: '/a/b/c' }]);
fails('copy from nowhere', {}, [{ op: 'copy', from: '/a', path: '/b' }]);
fails('unknown operation', {}, [{ op: 'merge', path: '/a', value: 1 }]);
fails('no value', { a: 1 }, [{ op: 'add', path: '/b' }]);
fails('no value to test', { a: 1 }, [{ op: 'test', path: '/a' }]);
fails('no path', {}, [{ op: 'add', value: 1 }]);
fails('no from', { a: 1 }, [{ op: 'move', path: '/b' }]);
fails('a pointer begins with a slash', { a: 1 }, [{ op: 'remove', path: 'a' }]);
fails('a wrong escape', { 'a~2': 1 }, [{ op: 'remove', path: '/a~2' }]);

test('a name like __proto__ is an ordinary member', () => {
  const after = applyPatch({}, [{ op: 'add', path: '/__proto__', value: { evil: true } }]);
  assert.strictEqual({}.evil, undefined);
  assert.deepStrictEqual(Object.keys(after), ['__proto__']);
});
test('what was passed in stays as it is', () => {
  const before = { a: { b: [1] } };
  const patch = [{ op: 'add', path: '/c', value: { d: [1] } }, { op: 'add', path: '/c/d/-', value: 2 }, { op: 'remove', path: '/a/b/0' }];
  const copies = JSON.stringify([before, patch]);
  const after = applyPatch(before, patch);
  assert.deepStrictEqual(after, { a: { b: [] }, c: { d: [1, 2] } });
  after.a.b.push('later');
  after.c.d.push('later');
  assert.strictEqual(JSON.stringify([before, patch]), copies);
});
test('nothing is half applied', () => {
  const before = { a: 1 };
  assert.throws(() => applyPatch(before, [{ op: 'replace', path: '/a', value: 2 }, { op: 'remove', path: '/x' }]));
  assert.deepStrictEqual(before, { a: 1 });
});
