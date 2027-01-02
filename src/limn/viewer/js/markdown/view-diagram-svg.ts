/** Rebuild the worker's static Mermaid drawing in a fresh SVG tree. */
const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
const MAX_ELEMENTS = 4096;
const MAX_COORDINATE = 32768;

// Both diagram types draw arrowheads as ordinary paths, circles or polygons. They need no identifiers,
// references, stylesheets or filters. The worker resolves the theme to literal colours.
const SHAPES = new Set(['g', 'rect', 'line', 'circle', 'ellipse', 'polygon', 'polyline', 'path', 'text']);
const TEXT_ELEMENTS = new Set(['text', 'tspan', 'title', 'desc']);

function coordinate(value: string): boolean {
  return /^-?\d{1,5}(?:\.\d{1,6})?$/.test(value) && Math.abs(Number(value)) <= MAX_COORDINATE;
}

// The worker emits absolute commands, one per segment. Bound the work of parsing and painting each path.
function validPath(value: string): boolean {
  if (!value.startsWith('M') || value.length > 16384) return false;
  for (const segment of value.split(/(?=[MLHVQCAZ])/)) {
    if (segment === 'Z') continue;
    const command = segment[0];
    const values = segment
      .slice(1)
      .trim()
      .split(/, *| +/);
    const count = { M: 2, L: 2, H: 1, V: 1, Q: 4, C: 6, A: 7 }[command];
    if (values.length !== count || !values.every(coordinate)) return false;
    if (command === 'A') {
      if (Number(values[0]) < 0 || Number(values[1]) < 0) return false;
      if (!/^[01]$/.test(values[3]) || !/^[01]$/.test(values[4])) return false;
    }
  }
  return true;
}

// Unknown attributes have no representation in the viewer. Malformed geometry or paint rejects the drawing.
function drawingAttribute(name: string, value: string): boolean | null {
  switch (name) {
    case 'fill':
    case 'stroke':
      return value === 'none' || /^#[\da-f]{6}$/i.test(value);
    case 'stroke-width':
      return coordinate(value) && Number(value) >= 0 && Number(value) <= 8;
    case 'stroke-linecap':
      return /^(butt|round|square)$/.test(value);
    case 'stroke-dasharray':
      return /^\d{1,2}(?:, ?\d{1,2})?$/.test(value);
    case 'text-anchor':
      return /^(start|middle|end)$/.test(value);
    case 'font-size':
      return /^(12|14)$/.test(value);
    case 'font-weight':
      return value === 'bold';
    case 'font-style':
      return value === 'italic';
    case 'transform': {
      const translation = /^translate\(([^,]+),([^)]+)\)$/.exec(value);
      return !!translation && coordinate(translation[1]) && coordinate(translation[2]);
    }
    case 'd':
      return validPath(value);
    case 'points': {
      if (value.length > 16384) return false;
      const values = value.split(/, *| +/);
      return values.length >= 4 && values.length % 2 === 0 && values.every(coordinate);
    }
    default:
      if (/^(x[12]?|y[12]?|cx|cy)$/.test(name)) return coordinate(value);
      if (/^(r|rx|ry|width|height)$/.test(name)) return coordinate(value) && Number(value) >= 0;
      return null;
  }
}

function allowedChild(parent: string, name: string): boolean {
  if (parent === 'svg' && (name === 'title' || name === 'desc')) return true;
  if (parent === 'text') return name === 'tspan';
  return (parent === 'svg' || parent === 'g') && SHAPES.has(name);
}

// Geometry comes from the worker. Only the viewer chooses the ink and paper colours.
// Leave open paths unfilled and solid arrowheads the same colour as their shafts.
function drawingPaint(name: string, key: string, value: string, attributes: Map<string, string>) {
  if ((key !== 'fill' && key !== 'stroke') || value === 'none') return value;
  if (attributes.get('class') === 'arrowhead') return 'var(--foreground)';
  const node = name === 'rect' || (attributes.has('stroke') && attributes.get('stroke') !== 'none' && name !== 'line');
  if (!node) return 'var(--foreground)';
  if (attributes.get('class') === 'actor')
    return key === 'fill' ? 'color-mix(in srgb, var(--primary) 6%, var(--card))' : 'var(--primary)';
  return key === 'fill' ? 'var(--secondary)' : 'var(--border-strong)';
}

function drawingRoot(attributes: Map<string, string>): SVGSVGElement | null {
  if (attributes.get('xmlns') !== SVG_NAMESPACE) return null;
  const bounds = attributes.get('viewBox')?.trim().split(/\s+/);
  if (!bounds || bounds.length !== 4 || !bounds.every(coordinate) || Number(bounds[2]) < 1 || Number(bounds[3]) < 1)
    return null;
  const drawing = document.createElementNS(SVG_NAMESPACE, 'svg');
  drawing.setAttribute('viewBox', bounds.join(' '));
  drawing.setAttribute('width', bounds[2]);
  drawing.setAttribute('font-family', 'Pretendard Variable, sans-serif');
  drawing.setAttribute('font-size', '14');
  drawing.setAttribute('fill', 'var(--foreground)');
  drawing.setAttribute('role', 'img');
  return drawing;
}

function drawingShape(name: string, attributes: Map<string, string>): SVGElement | null {
  if (attributes.has('xmlns')) return null;
  if (name === 'path' && !attributes.has('d')) return null;
  if ((name === 'polygon' || name === 'polyline') && !attributes.has('points')) return null;
  const shape = document.createElementNS(SVG_NAMESPACE, name);
  for (const [key, value] of attributes) {
    const allowed = drawingAttribute(key, value);
    if (allowed === false) return null;
    if (allowed) shape.setAttribute(key, drawingPaint(name, key, value, attributes));
  }
  if (name === 'text' && attributes.get('xml:space') === 'preserve')
    shape.setAttributeNS('http://www.w3.org/XML/1998/namespace', 'xml:space', 'preserve');
  return shape;
}

const ENTITIES = new Map([
  ['amp', '&'],
  ['lt', '<'],
  ['gt', '>'],
  ['quot', '"'],
  ['apos', "'"],
]);

function appendLabel(parent: SVGElement, text: string): boolean {
  if (!TEXT_ELEMENTS.has(parent.localName)) return !text.trim();
  if (/&(?!(?:amp|lt|gt|quot|apos);)/.test(text)) return false;
  const label = text.replace(/&(\w+);/g, (entity: string, name: string) => ENTITIES.get(name) ?? entity);
  parent.append(document.createTextNode(label));
  return true;
}

/** The words of one label. A piece of it with a place of its own (x) starts a line, which parts it from the words before;
 * one without goes on in the same line, as a bold or slanted part of a word does. */
function labelWords(label: Element): string {
  return Array.from(label.childNodes, (piece) =>
    piece instanceof Element && piece.hasAttribute('x') ? ' ' + piece.textContent : piece.textContent,
  )
    .join('')
    .trim();
}

/** Read only the worker's tags and double-quoted attributes. Even a detached XML parser in
 * WebKit can trigger page policy reports for inline styles and its own malformed-input error page. */
export function diagramSvg(raw: string): SVGSVGElement | null {
  if (raw.length > 1024 * 1024) return null;
  // A sticky match reads a closing tag, an opening or empty tag, or plain text without skipping any input.
  const token = /<\/([a-z]+)>|<([a-z]+)((?: [\w:-]+="[^"<>]*")*) *(\/?)>|([^<]+)/y;
  const stack: SVGElement[] = [];
  let drawing: SVGSVGElement | null = null;
  let elements = 0;
  let characters = 0;
  while (token.lastIndex < raw.length) {
    const match = token.exec(raw);
    if (!match) return null;
    const [, closing, name, fields, empty, text] = match;
    const parent = stack.at(-1);
    if (text) {
      characters += text.length;
      if (characters > 65536 || !parent || !appendLabel(parent, text)) return null;
    } else if (closing) {
      if (stack.pop()?.localName !== closing) return null;
    } else {
      if (++elements > MAX_ELEMENTS || stack.length >= 32) return null;
      const attributes = new Map<string, string>();
      for (const [, key, value] of fields.matchAll(/ ([\w:-]+)="([^"]*)"/g)) {
        if (attributes.has(key) || attributes.size >= 32) return null;
        attributes.set(key, value);
      }
      if (!parent) {
        if (drawing || name !== 'svg' || empty) return null;
        drawing = drawingRoot(attributes);
        if (!drawing) return null;
        stack.push(drawing);
      } else {
        if (!allowedChild(parent.localName, name)) return null;
        const shape = drawingShape(name, attributes);
        if (!shape) return null;
        parent.append(shape);
        if (!empty) stack.push(shape);
      }
    }
  }
  if (stack.length || !drawing?.querySelector('rect,line,circle,ellipse,polygon,polyline,path,text')) return null;
  // A title or description (accTitle, accDescr) comes as it was written, with the tag that ends a label's line.
  for (const said of drawing.querySelectorAll('title,desc'))
    said.textContent = (said.textContent || '').replace(/<br[ \t]*\/?>/gi, ' ');
  const description =
    drawing.querySelector('title')?.textContent || Array.from(drawing.querySelectorAll('text'), labelWords).join(' · ');
  drawing.setAttribute('aria-label', description || 'Mermaid');
  return drawing;
}
