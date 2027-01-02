/** One untrusted Markdown fence per dedicated worker. The worker says {ready: true} once its code has arrived, then
 * answers the fence. The caller terminates stalled work and validates the returned SVG. */
import { preprocess } from '@mermaid-js/core/preprocess';
import { flowchart } from '@mermaid-js/diagram-flowchart';
import { sequence } from '@mermaid-js/diagram-sequence';
import mermaid from '@mermaid-js/mermaid-base';

const MAX_BYTES = 16 * 1024;
// The one tag a label may hold: Mermaid ends the line there and draws no HTML for it. Only on one line of the source - a
// sequence diagram ends a statement at the line's end and would draw the first half of a broken tag as text.
const LINE_BREAK = /<br[ \t]*\/?>/gi;
const statements = new Set([
  'Document',
  'Header',
  'AccTitle',
  'AccDescr',
  'Chain',
  'Node',
  'Edge',
  'Subgraph',
  'Direction',
  'Participant',
  'ParticipantRef',
  'Message',
  'Note',
  'Activation',
  'Fragment',
  'Section',
  'Autonumber',
  'Title',
]);

// A flowchart's own colours and strokes. The viewer paints every diagram itself, so these say nothing it could show.
const paint = new Set(['ClassDef', 'Class', 'Style', 'LinkStyle']);

/** The program without the statements and :::class marks that only choose its paint, each gone from the place the parser
 * read it at: a label that holds the same words keeps them. */
function unpainted(code, tree) {
  const cuts = [];
  const visit = (node) => {
    const { start, end } = node.range;
    if (paint.has(node.type)) cuts.push([start, end]);
    else if (node.className !== undefined) {
      const mark = /[ \t]*:::[ \t]*[^\s:]+$/.exec(code.slice(start, end));
      if (mark) cuts.push([start + mark.index, end]);
    }
    node.children?.forEach(visit);
  };
  visit(tree);
  let plain = '';
  let from = 0;
  for (const [start, end] of cuts.sort(([a], [b]) => a - b)) {
    plain += code.slice(from, start);
    from = end;
  }
  return plain + code.slice(from);
}

/** Check the parser's complete tree, including nested statements. Exclude classes and @{...} metadata on ordinary nodes. */
function supported(node) {
  return (
    statements.has(node.type) &&
    node.className === undefined &&
    node.dataRange === undefined &&
    (node.children === undefined || node.children.every(supported))
  );
}

/** Only the two bundled grammars can reach layout. Never return Mermaid diagnostics containing manuscript text. */
async function draw(data) {
  if (!data || typeof data.code !== 'string' || Object.keys(data).length !== 1) return { error: 'invalid' };
  const { code } = data;
  if (code.length > MAX_BYTES || new TextEncoder().encode(code).length > MAX_BYTES) return { error: 'limit' };

  const pre = preprocess(code);
  if (pre.frontMatter || pre.directives.length || pre.diagnostics.length || code.includes('%%{'))
    return { error: 'unsupported' };
  // Exclude other HTML and Markdown links/images even when the renderer would display them as plain text.
  if (/<[!?/]?[a-z][^<>]*>|\]\s*\(|\b(?:https?:\/\/|mailto:|javascript:|data:)/i.test(code.replace(LINE_BREAK, ' ')))
    return { error: 'unsupported' };
  await mermaid.registerPlugins([flowchart, sequence]);
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'stricter',
    linkSchemes: [],
    imageLabels: false,
    deterministic: true,
    fontFamily: 'Pretendard Variable, sans-serif',
    flowchart: { useMaxWidth: false },
    sequence: { useMaxWidth: false },
    themeVariables: { dropShadow: 'none' },
    output: { cssVariables: false, dataAst: false },
    limits: { maxSourceLength: MAX_BYTES, maxEdges: 256, maxNodes: 256, maxDepth: 32, maxOutputLength: 1024 * 1024 },
  });
  const painted = await mermaid.prepare(code);
  const plain = unpainted(code, painted.parse.ast);
  const { parse, warnings } = plain === code ? painted : await mermaid.prepare(plain);
  if (warnings.length || !supported(parse.ast)) return { error: 'unsupported' };
  const result = await mermaid.render('limn', plain);
  // Mermaid emits an empty style on the SVG root even with CSS variables and automatic sizing disabled.
  const svg = result.svg.replace(' style=""', '');
  if (
    result.warnings.length ||
    /<(?:a|image|foreignObject|script|style|use|animate\w*|set)\b|<[^>]*\s(?:[\w-]+:)?(?:href|on\w+|style)\s*=/i.test(
      svg,
    )
  ) {
    return { error: 'unsupported' };
  }
  return { svg };
}

self.addEventListener(
  'message',
  async ({ data }) => {
    try {
      self.postMessage(await draw(data));
    } catch (error) {
      const reason =
        error?.code === 'LIMIT' ? 'limit' : error?.code === 'UNSUPPORTED_DIAGRAM' ? 'unsupported' : 'invalid';
      self.postMessage({ error: reason });
    } finally {
      self.close();
    }
  },
  { once: true },
);
// Only a page that knows the word is told: one opened before an update takes any first reply for the drawing's.
if (self.name === 'ready') self.postMessage({ ready: true });
