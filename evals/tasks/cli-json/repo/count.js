#!/usr/bin/env node
'use strict';
// Counts lines, words and characters: node count.js FILE...
const fs = require('fs');

function count(text) {
  const words = text.split(/\s+/).filter(Boolean).length;
  const lines = text === '' ? 0 : text.split('\n').length - (text.endsWith('\n') ? 1 : 0);
  return { lines, words, characters: [...text].length };
}

function main(args) {
  if (args.length === 0) {
    console.error('usage: count.js FILE...');
    return 2;
  }
  for (const file of args) {
    const { lines, words, characters } = count(fs.readFileSync(file, 'utf8'));
    console.log(`${lines} ${words} ${characters} ${file}`);
  }
  return 0;
}

module.exports = { count };
if (require.main === module) process.exitCode = main(process.argv.slice(2));
