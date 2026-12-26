/** Rules of the viewer run in Node, and seeded cases for them.
 *
 * Most of the viewer's rules live in modules that also hold elements of the page, which Node cannot import. pulled()
 * takes them out of the built script instead, as the Python tests do (extract_js_fn), with every top-level name they
 * read; a rule whose names reach the page fails to load here and belongs in a browser test. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const BUILT = new URL('../../src/limn/viewer/dist/viewer.js', import.meta.url);
/** The built script's top-level statements by the names they declare, read once. */
let declared;
function declarations() {
  if (declared) return declared;
  const text = readFileSync(BUILT, 'utf8'),
    tree = ts.createSourceFile('viewer.js', text, ts.ScriptTarget.Latest, true);
  declared = new Map();
  for (const statement of tree.statements) {
    if (ts.isFunctionDeclaration(statement)) declared.set(statement.name.text, statement);
    else if (ts.isVariableStatement(statement))
      for (const { name } of statement.declarationList.declarations)
        if (ts.isIdentifier(name)) declared.set(name.text, statement);
  }
  return declared;
}

/** The named functions of the built script, by name. `values` stands in for top-level names the rules read. */
export function pulled(names, values = {}) {
  const all = declarations(),
    wanted = new Set(),
    todo = [...names];
  // the names a statement reads from outside: no member of an object, no parameter or variable of its own
  const visit = (statement) => {
    const read = new Set(),
      own = new Set();
    const walk = (node) => {
      const { parent } = node;
      if (ts.isIdentifier(node)) {
        if (
          (ts.isParameter(parent) || ts.isVariableDeclaration(parent) || ts.isBindingElement(parent)) &&
          parent.name === node
        )
          own.add(node.text);
        else if (!((ts.isPropertyAccessExpression(parent) || ts.isPropertyAssignment(parent)) && parent.name === node))
          read.add(node.text);
      }
      ts.forEachChild(node, walk);
    };
    walk(statement);
    todo.push(...[...read].filter((name) => all.has(name) && !own.has(name)));
  };
  const seen = new Set(Object.keys(values));
  while (todo.length) {
    const name = todo.pop();
    if (seen.has(name)) continue;
    seen.add(name);
    assert.ok(all.has(name), `the built script declares no ${name}`);
    if (!wanted.has(all.get(name))) visit(all.get(name));
    wanted.add(all.get(name));
  }
  const source = [...wanted].sort((first, second) => first.pos - second.pos).map((statement) => statement.getText());
  const run = new Function(
    ...Object.keys(values),
    `'use strict';\n${source.join('\n')}\nreturn {${names.join(', ')}};`,
  );
  return run(...Object.values(values));
}

/** Random choices that are the same on every run. */
export function choices(seed) {
  let state = seed >>> 0;
  const next = () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed;
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
  const int = (low, high) => low + Math.floor(next() * (high - low + 1));
  return {
    int,
    chance: (share) => next() < share,
    pick: (list) => list[int(0, list.length - 1)],
    many: (low, high, make) => Array.from({ length: int(low, high) }, (_, index) => make(index)),
  };
}

/** Runs `check` over `count` seeded cases of `make`; the smallest case that fails is the one reported. */
export function holds(count, make, check) {
  let worst = null;
  for (let seed = 1; seed <= count; seed++) {
    const given = make(choices(seed * 7919));
    try {
      check(given);
    } catch (error) {
      const size = JSON.stringify(given).length;
      if (!worst || size < worst.size) worst = { size, seed, given, error };
    }
  }
  if (worst) assert.fail(`case ${worst.seed}: ${JSON.stringify(worst.given)}\n${worst.error.message}`);
}
