import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const source = fs.readFileSync(new URL('../static/kern-view.js', import.meta.url), 'utf8');

// A field the view never holds reads as undefined, and the helpers that take the server's values accept undefined, so a pair a record decides would say it has none.
test('the view reads only the fields it holds', () => {
  const start = source.indexOf('  const view = {\n');
  const literal = source.slice(start, source.indexOf('\n  };', start));
  const held = new Set([...literal.matchAll(/^ {4}(\w+)[:,]/gm)].map(([, name]) => name));
  for (const [, name] of source.matchAll(/\bview\.(\w+) = /g)) held.add(name);
  const read = new Set([...source.matchAll(/(?<![\w-])view\.(\w+)/g)].map(([, name]) => name));
  read.delete('js');
  for (const [, names] of source.matchAll(/\{([^{}]*)\} = view;/g)) for (const name of names.split(',')) read.add(name.split(':')[0].trim());
  assert.ok(held.has('model') && read.has('model'));
  assert.deepEqual([...read].filter((name) => !held.has(name)), []);
});
