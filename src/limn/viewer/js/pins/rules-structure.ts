// Structural evidence for reading pins. Source strings are never evaluated or used as file paths.
interface StructureBlock {
  lo: number;
  hi: number;
  kind: string;
  labels: string[];
  assets: string[];
  caption: string;
}

interface StructureHit {
  lo: number;
  hi: number;
  evidence: 'label' | 'asset' | 'caption' | 'anchor' | 'content';
}

function structureWindow(lines: string[], start = 1) {
  if (!Number.isSafeInteger(start) || start < 1 || !Number.isSafeInteger(start + lines.length) || lines.length > 512)
    return false;
  let size = 0;
  for (const line of lines) {
    size += line.length;
    if (size > 131072) return false;
  }
  return true;
}

function structureText(text: string) {
  return text
    .normalize('NFC')
    .replace(/\\(?:emph|textbf|textit|textrm|text|underline)\b/g, '')
    .replace(/[{}\s]/g, '');
}

// A generic wrapper, placement flags or a table's alignment columns cannot establish identity.
function structureContent(text: string) {
  return structureText(text.replace(/\\(?:begin|end)\s*\{[^{}]*\}(?:\[[^\]]*\])?|\\[a-zA-Z]+|#\w+/g, ''));
}

function structureDistinct(text: string) {
  return text.length >= 10 && new Set(text.match(/[\p{L}\p{N}]/gu)).size >= 6;
}

function structureCaption(source: string) {
  const prefix = /\\caption\*?\s*(?:\[[^\]]*\]\s*)?\{|\bcaption\s*:\s*\[/.exec(source);
  if (!prefix) return '';
  const start = prefix.index + prefix[0].length;
  const open = source[start - 1],
    close = open === '{' ? '}' : ']';
  let depth = 1;
  for (let i = start; i < source.length; i++) {
    if (source[i] === '\\') i++;
    else if (source[i] === open) depth++;
    else if (source[i] === close && --depth === 0) return source.slice(start, i).trim();
  }
  return '';
}

function structureKeys(text: string) {
  const labels: string[] = [],
    assets: string[] = [];
  for (const token of text.matchAll(/\\label\s*\{([^{}\s]+)\}|<([\p{L}\p{N}_:.-]+)>/gu))
    labels.push(token[1] || token[2]);
  for (const token of text.matchAll(
    /\\(?:includegraphics|includesvg|includepdf|input|include|pgfimage|lstinputlisting)\*?\s*(?:\[[^\]]*\]\s*)?\{([^{}\\]+)\}|\b(?:image|read|csv)\s*\(\s*"([^"\n]+)"/g,
  ))
    assets.push((token[1] || token[2]).trim().replace(/^\.\//, ''));
  return { labels, assets, caption: structureCaption(text) };
}

// Keep line numbers while stripping comments and literal examples. Neither language's
// macros are expanded. A block cut off by the snippet boundary is not a candidate.
function structureSource(lines: string[]) {
  let literal = '',
    fence = false,
    comment = false;
  const typst = lines.some((line) => /^\s*(?:#\w|<[^>]+>\s*$)|\$\s*<[^>]+>/.test(line));
  return lines.map((line) => {
    if (literal) {
      if (line.includes('\\end{' + literal + '}')) literal = '';
      return '';
    }
    if (/^\s*```/.test(line)) {
      fence = !fence;
      return '';
    }
    if (fence) return '';
    let clean = '';
    for (let i = 0; i < line.length; i++) {
      const char = line[i],
        next = line[i + 1];
      if (comment) {
        if (char === '*' && next === '/') {
          comment = false;
          i++;
        }
      } else if (typst && char === '"') {
        clean += char;
        while (++i < line.length) {
          clean += line[i];
          if (line[i] === '"') break;
          if (line[i] === '\\' && line[i + 1]) clean += line[++i];
        }
      } else if ((!typst && char === '%') || (typst && char === '/' && next === '/')) break;
      else if (typst && char === '/' && next === '*') {
        comment = true;
        i++;
      } else if (char === '\\' && next) clean += char + line[++i];
      else clean += char;
    }
    const begin = /\\begin\{(verbatim\*?|lstlisting|minted|comment)\}/.exec(clean);
    if (begin) {
      if (!clean.includes('\\end{' + begin[1] + '}')) literal = begin[1];
      return '';
    }
    return clean;
  });
}

function structureBlocks(lines: string[], start: number): StructureBlock[] {
  if (!structureWindow(lines, start)) return [];
  const clean = structureSource(lines),
    blocks: StructureBlock[] = [];
  const stack: { row: number; env: string }[] = [];
  let call: { row: number; kind: string; closing: string[] } | null = null,
    math = -1;
  // Bound work even when many blocks or nested structures share a long source line.
  let remaining = 524288;
  function add(first: number, last: number, kind: string) {
    if (remaining < 0) return;
    if (/^\s*<[\p{L}\p{N}_:.-]+>\s*$/u.test(clean[last + 1] || '')) last++;
    for (let index = first; index <= last; index++) remaining -= clean[index].length;
    if (remaining < 0) return;
    const keys = structureKeys(clean.slice(first, last + 1).join('\n'));
    blocks.push({ lo: start + first, hi: start + last, kind: kind.replace(/\*$/, ''), ...keys });
  }
  for (const [row, line] of clean.entries()) {
    if (remaining < 0 || blocks.length > 512) return [];
    for (const token of line.matchAll(/\\(begin|end)\s*\{([\w*.-]+)\}|\\(\[|\])/g)) {
      const env = token[2] || 'equation';
      if (token[1] === 'begin' || token[3] === '[') {
        if (stack.length === 24) return [];
        stack.push({ row, env });
      } else {
        const opened = stack.pop();
        if (opened?.env === env && env !== 'document') add(opened.row, row, env);
        else stack.length = 0;
      }
    }
    if (call === null) {
      const typ = /^\s*#(figure|table|image|block|box|grid|math\.equation)\s*[(\[]/.exec(line);
      if (typ) call = { row, kind: typ[1].replace(/^math\./, ''), closing: [] };
    }
    if (call) {
      for (const token of line.matchAll(/"(?:[^"\\]|\\.)*"|[()\[\]]/g)) {
        if (token[0].startsWith('"')) continue;
        if (token[0] === '(' || token[0] === '[') {
          if (call.closing.length >= 64) return [];
          call.closing.push(token[0] === '(' ? ')' : ']');
        } else if (call.closing.pop() !== token[0]) {
          call = null;
          break;
        } else if (!call.closing.length) {
          if (line[token.index + 1] === '[') continue;
          add(call.row, row, call.kind);
          call = null;
          break;
        }
      }
    } else if (math >= 0 || /^\s*\$/.test(line)) {
      for (const token of line.matchAll(/\\.|\$\$?/g)) {
        if (!token[0].startsWith('$')) continue;
        if (math >= 0) {
          add(math, row, 'equation');
          math = -1;
        } else math = row;
      }
    }
  }
  if (remaining < 0 || blocks.length > 512) return [];
  return blocks.sort((left, right) => left.lo - right.lo || right.hi - left.hi);
}

function structureFamily(kind: string) {
  const key = kind.replace(/^env:/, '').replace(/\*$/, '');
  if (/^(equation|align|alignat|gather|multline|displaymath|eqnarray|flalign|math)$/.test(key)) return 'equation';
  if (/^(figure|wrapfigure|sidewaysfigure|image)$/.test(key)) return 'figure';
  if (/^(table|wraptable|sidewaystable|longtable)$/.test(key)) return 'table';
  return key;
}

// A label can survive a wholesale rewrite. Use weaker evidence only if no label survives.
// Duplicate identities, conflicting subfigures or a bare line number do not resolve a pin.
function matchStructure(
  pin: Pin,
  lines: string[],
  start: number,
  prior: string[] = [],
  renames: ReadonlyMap<string, string> = new Map(),
): StructureHit | null {
  if (!structureWindow(lines, start) || !structureWindow(prior)) return null;
  const head = pin.anchor?.head || '',
    tail = pin.anchor?.tail || '';
  if (head.length + tail.length + (pin.quote?.length || 0) > 16384) return null;
  const source = structureSource(prior.length ? prior : [head, tail]).join('\n');
  const old = structureKeys(source);
  const kind = pin.kind?.startsWith('env:') ? pin.kind : structureBlocks(prior, 1)[0]?.kind;
  const blocks = structureBlocks(lines, start).filter(
    (block) => !kind || structureFamily(block.kind) === structureFamily(kind),
  );
  function hit(block: StructureBlock, evidence: StructureHit['evidence']): StructureHit {
    return { lo: block.lo, hi: block.hi, evidence };
  }
  const labels = new Set(old.labels);
  const labelled = blocks.filter((block) => block.labels.some((label) => labels.has(label)));
  if (labelled.length) return labelled.length === 1 ? hit(labelled[0], 'label') : null;
  const assets = new Set(old.assets.map((asset) => renames.get(asset) ?? asset));
  const images = blocks.filter((block) => block.assets.some((asset) => assets.has(asset)));
  if (images.length === 1) return hit(images[0], 'asset');
  const caption = structureText(old.caption),
    quote = structureText(pin.quote || '');
  const candidates = images.length ? images : blocks;
  const captions = candidates.filter((block) => {
    const current = structureText(block.caption);
    return (structureDistinct(caption) && current === caption) || (structureDistinct(quote) && current.includes(quote));
  });
  if (captions.length) return captions.length === 1 ? hit(captions[0], 'caption') : null;
  const clean = structureSource(lines);
  if (prior.length && structureDistinct(structureContent(source))) {
    // Preserve semantic control words (in particular symbols inside equations) in the comparison.
    const content = structureText(source);
    const same = candidates.filter(
      (block) => structureText(clean.slice(block.lo - start, block.hi - start + 1).join('\n')) === content,
    );
    if (same.length) return same.length === 1 ? hit(same[0], 'content') : null;
  }
  for (const key of new Set([head, tail])) {
    if (!structureDistinct(structureContent(key))) continue;
    const anchor = structureText(key);
    const matches = clean.flatMap((line, index) => (structureText(line) === anchor ? [start + index] : []));
    if (matches.length !== 1) continue;
    const containing = candidates.filter((block) => block.lo <= matches[0] && block.hi >= matches[0]);
    if (containing.length === 1 && kind) return hit(containing[0], 'anchor');
    if (!kind) return { lo: matches[0], hi: matches[0], evidence: 'anchor' };
  }
  return null;
}

export { matchStructure, structureBlocks };
