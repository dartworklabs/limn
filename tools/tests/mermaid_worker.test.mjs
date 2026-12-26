/** Run the shipped worker in a fresh DOM-free thread. Bridge only the dedicated worker message and close APIs. */
import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';
import { Worker } from 'node:worker_threads';

const moduleURL = new URL('../../src/limn/vendor/mermaid/worker.mjs', import.meta.url);
const harness = `
  const {parentPort,workerData} = require('node:worker_threads');
  globalThis.self = new EventTarget();
  self.name = workerData.name;
  self.close = () => parentPort.close();
  self.postMessage = data => parentPort.postMessage(data);
  import(workerData.href).then(() => {
    parentPort.on('message', requests => {
      for (const data of requests) self.dispatchEvent(new MessageEvent('message',{data}));
    });
  });
`;

/** Every reply of a worker by that name to the requests queued before its startup; it fails if it never closes itself. */
async function replies(name, requests) {
  const worker = new Worker(harness, { eval: true, workerData: { href: moduleURL.href, name } });
  const answers = [];
  worker.on('message', (data) => answers.push(data));
  try {
    const exited = once(worker, 'exit', { signal: AbortSignal.timeout(5000) });
    worker.postMessage(requests);
    assert.deepEqual(await exited, [0]);
    return answers;
  } finally {
    await worker.terminate();
  }
}

/** The one drawing a worker that is asked to say when it is ready gives to the requests. */
async function send(...requests) {
  const [ready, reply, ...more] = await replies('ready', requests);
  assert.deepEqual(ready, { ready: true });
  assert.equal(more.length, 0);
  return reply;
}

test('one worker answers the first request only, with plain Korean SVG and fixed paint', async () => {
  const code = 'graph TD\nsubgraph 검토\nA[초안] --> B[수정]\nend';
  const reply = await send({ code }, { code: 'sequenceDiagram\nA->>B: 결정' }, null);
  assert.deepEqual(Object.keys(reply), ['svg']);
  assert.match(reply.svg, /<text\b[^>]*>초안<\/text>/);
  assert.doesNotMatch(reply.svg, /결정|<foreignObject|<style| style=|var\(/i);
});

test('a page from before the ready message, which names no worker, gets the drawing as its first reply', async () => {
  const [first, ...more] = await replies('', [{ code: 'graph TD\nA --> B' }]);
  assert.match(first.svg, /<svg/);
  assert.equal(more.length, 0);
});

test('invalid messages, syntax errors and unavailable diagrams return no source or partial picture', async () => {
  for (const data of [
    null,
    {},
    { code: 1 },
    { code: 'graph TD\nA-->B', config: {} },
    { code: 'flowchart TD\nA[broken' },
  ]) {
    assert.deepEqual(await send(data), { error: 'invalid' });
  }
  assert.deepEqual(await send({ code: 'pie\n"검토": 1' }), { error: 'unsupported' });
});

test('a program with its own colours is drawn as the same program without them', async () => {
  const drawn = async (code) => {
    const { svg, error } = await send({ code });
    assert.equal(error, undefined, code);
    return svg;
  };
  const plain = await drawn('graph LR\nsubgraph test\nA[초안] --> B{검토}\nend\nB & C --> D["a:::b"]');
  for (const code of [
    'graph LR\nsubgraph test\nA[초안] --> B{검토}\nstyle A fill:red,stroke-width:4px\nend\nB & C --> D["a:::b"]',
    'graph LR\nsubgraph test\nA[초안]:::hot --> B{검토}:::cold\nend\nB:::cold & C --> D["a:::b"]:::hot',
    'graph LR\nclassDef hot,cold fill:#fdd,stroke:#900,color:#000;\nsubgraph test\nA[초안] --> B{검토}\nend\n' +
      'B & C --> D["a:::b"]; class A,B hot;\nclass C cold\nstyle test fill:#eee %% paper',
    'graph LR\nsubgraph test\nA[초안] --> B{검토}\nend\nB & C --> D["a:::b"]\n' +
      'classDef default fill:#fff\nlinkStyle 0,1 stroke:red,stroke-width:4px\nlinkStyle default stroke:blue',
  ])
    assert.equal(await drawn(code), plain, code);
  // What is not paint stays refused beside it, and a program is still read whole.
  for (const code of [
    'graph LR\nA:::hot --> B\nclassDef hot fill:red\nclick A "/local"',
    'graph LR\nA --> B\nstyle A fill:red\nA@{ img: "/image.png" }',
    'graph LR\nA --> B\nclassDef hot background:url(https://example.com/a.png)',
  ])
    assert.deepEqual(await send({ code }), { error: 'unsupported' }, code);
  assert.deepEqual(await send({ code: 'graph LR\nstyle A fill:red\nA[broken' }), { error: 'invalid' });
});

test('reject directives, HTML, images, clicks and links even inside groups', async () => {
  for (const code of [
    '---\nconfig:\n  theme: dark\n---\nflowchart LR\nA-->B',
    'flowchart LR\n%%{init: {"securityLevel":"loose"}}%%\nA-->B',
    'graph LR\nA["<b>rich</b>"]',
    'graph LR\nA@{ img: "/image.png", label: "test" }',
    'graph LR\nA --> B\nclick A "/local"',
    'graph LR\nA --> B\nclick A call onClick()',
    'sequenceDiagram\nA->>B: [link](/local)',
    'sequenceDiagram\nloop 다시\nlink A: local @ /local\nA->>B: 검토\nend',
    'sequenceDiagram\nA->>B: test\nproperties A: {"action":"test"}',
    'sequenceDiagram\nrect red\nA->>B: 확인\nend',
  ]) {
    assert.deepEqual(await send({ code }), { error: 'unsupported' }, code);
  }
});

test('a plain line break in a label draws two lines, and any other tag or attribute stays refused', async () => {
  const twoLines = /<tspan\b[^>]*>초안<\/tspan><tspan\b[^>]*>검토<\/tspan>/;
  for (const code of [
    'graph LR\nA["초안<br/>검토"] --> B',
    'graph LR\nA[초안<br>검토] --> B',
    'graph LR\nA --> |초안<BR />검토| B',
    'graph LR\nsubgraph s["초안<br/>검토"]\nA --> B\nend',
    'sequenceDiagram\nparticipant A as 초안<br/>검토\nA->>B: 요청',
    'sequenceDiagram\nA->>B: 초안<br/>검토',
  ]) {
    assert.match((await send({ code })).svg ?? '', twoLines, code);
  }
  for (const label of ['a<br onclick=go()>b', 'a<br/ >b', 'a<br//>b', 'a<br/><i>b</i>', 'a<b<br/>r>b', '[a]<br/>(b)']) {
    assert.deepEqual(await send({ code: `graph LR\nA["${label}"]` }), { error: 'unsupported' }, label);
  }
  // Mermaid does not read a tag over two lines: the participant would be drawn as 'x<br'.
  assert.deepEqual(await send({ code: 'sequenceDiagram\nparticipant A as x<br\n/>\nA->>B: y' }), {
    error: 'unsupported',
  });
});

test('the 16 KiB limit counts UTF-8 bytes and a short source cannot expand to more than 256 edges', async () => {
  const start = 'sequenceDiagram\nA->>B: 요청\n%%';
  const code = start + 'x'.repeat(16384 - Buffer.byteLength(start));
  assert.ok((await send({ code })).svg);
  assert.deepEqual(await send({ code: code + 'x' }), { error: 'limit' });
  const nodes = Array.from({ length: 17 }, (_, i) => 'x' + i).join(' & ');
  assert.deepEqual(await send({ code: 'flowchart TD\n' + nodes + ' --> ' + nodes }), { error: 'limit' });
});
