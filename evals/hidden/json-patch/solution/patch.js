'use strict';

const has = (object, name) => Object.prototype.hasOwnProperty.call(object, name);
const set = (object, name, value) => Object.defineProperty(object, name, { value, writable: true, enumerable: true, configurable: true });

function parse(pointer) {
  if (typeof pointer !== 'string' || (pointer !== '' && pointer[0] !== '/')) throw new Error(`not a JSON pointer: ${pointer}`);
  if (/~(?![01])/.test(pointer)) throw new Error(`wrong escape in ${pointer}`);
  return pointer.split('/').slice(1).map((name) => name.replace(/~1/g, '/').replace(/~0/g, '~'));
}

function index(list, name, end) {
  if (!/^(0|[1-9][0-9]*)$/.test(name) || Number(name) >= end) throw new Error(`no such place in an array: ${name}`);
  return Number(name);
}

function step(at, name) {
  if (Array.isArray(at)) return at[index(at, name, at.length)];
  if (at === null || typeof at !== 'object' || !has(at, name)) throw new Error(`there is no ${name}`);
  return at[name];
}

function same(a, b) {
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return a === b;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const names = Object.keys(a);
  return names.length === Object.keys(b).length && names.every((name) => has(b, name) && same(a[name], b[name]));
}

// Applies a JSON Patch (RFC 6902) and returns the new document.
function applyPatch(document, patch) {
  if (!Array.isArray(patch)) throw new Error('a patch is an array');
  let root = structuredClone(document);
  const get = (path) => path.reduce(step, root);

  function add(path, value) {
    if (path.length === 0) {
      root = value;
      return;
    }
    const parent = get(path.slice(0, -1));
    const name = path.at(-1);
    if (Array.isArray(parent)) parent.splice(name === '-' ? parent.length : index(parent, name, parent.length + 1), 0, value);
    else if (parent !== null && typeof parent === 'object') set(parent, name, value);
    else throw new Error('only objects and arrays have members');
  }

  function remove(path) {
    const value = get(path);
    if (path.length === 0) root = undefined;
    else {
      const parent = get(path.slice(0, -1));
      if (Array.isArray(parent)) parent.splice(Number(path.at(-1)), 1);
      else delete parent[path.at(-1)];
    }
    return value;
  }

  for (const operation of patch) {
    if (operation === null || typeof operation !== 'object') throw new Error('an operation is an object');
    const { op } = operation;
    const path = parse(operation.path);
    const value = () => {
      if (!has(operation, 'value') || operation.value === undefined) throw new Error(`${op} needs a value`);
      return structuredClone(operation.value);
    };
    if (op === 'add') add(path, value());
    else if (op === 'remove') remove(path);
    else if (op === 'replace') {
      const replacement = value();
      remove(path);
      add(path, replacement);
    } else if (op === 'move') {
      const from = parse(operation.from);
      if (path.length > from.length && from.every((name, i) => name === path[i])) throw new Error('cannot move into itself');
      add(path, remove(from));
    } else if (op === 'copy') add(path, structuredClone(get(parse(operation.from))));
    else if (op === 'test') {
      if (!same(get(path), value())) throw new Error(`${operation.path} is different`);
    } else throw new Error(`unknown operation: ${op}`);
  }
  return root;
}

module.exports = { applyPatch };
