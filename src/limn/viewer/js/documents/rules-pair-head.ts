// ------------------------------------------------ Translation pair: a lag row's head as words
// A lag row's head (GET /api/pair lag[].source.head) is the first ROWS_HEAD characters of the source paragraph as it
// stands in the .tex file: `30\%`, `Fig.~\ref{fig:arch}`, `\citep{smith2020}`. The row is titled by it so the person
// knows the paragraph again, and the markup is in the way of that. readableHead shows the words instead: escaped
// characters as themselves, ties and spacing commands as spaces, a reference as its label key (`fig:arch`, an
// equation's `(eq:loss)`), a citation as its keys in brackets (`[smith2020]`), a command around words as those words,
// a link or coloured words as the words, and a command that prints nothing the reader would recognise the paragraph by (\label, \begin,
// \includegraphics, a command with no argument) dropped. The head is cut at a character count, so its end may cut a
// command short: what is left of one is dropped, and the words of a group left open are kept. Pairs are LaTeX
// documents only (docs/handbook/operations.md --pair), so the head is always LaTeX.

// Commands whose argument is a label, printed as its number: shown as the key; \eqref's in parentheses, as it prints.
const REFERENCE_COMMANDS = new Set(['ref', 'autoref', 'cref', 'Cref', 'pageref', 'nameref', 'vref', 'Vref']);
const EQUATION_REFERENCE = 'eqref';
// Citation commands (natbib, biblatex and LaTeX's own), with or without a star: their keys shown in brackets.
const CITATION_COMMAND = /^(?:[Cc]ite\w*|[Pp]arencite|[Tt]extcite|[Aa]utocite|[Ff]ootcite|[Ss]martcite)\*?$/;
// Commands dropped with their optional arguments and their one braced argument: they print no words, or none the
// paragraph is known by.
const DROPPED_COMMANDS = new Set([
  'label',
  'color',
  'begin',
  'end',
  'includegraphics',
  'input',
  'include',
  'vspace',
  'hspace',
  'bibliography',
  'bibliographystyle',
]);
// Commands whose first argument is dropped and whose words after it are kept: a link's address or a colour's name
// before its words.
const SECOND_KEPT_COMMANDS = new Set(['href', 'textcolor', 'colorbox']);
// Commands outside the tables above that take optional arguments ([...]) before their braced one: sectioning, a
// caption, an item's label, a footnote's mark. No other command takes any, so a bracket after one is the paragraph's
// own (`$x \in [0,1)$`, `\noindent [a, b] is`).
const OPTION_COMMANDS = new Set([
  'part',
  'chapter',
  'section',
  'subsection',
  'subsubsection',
  'paragraph',
  'subparagraph',
  'caption',
  'item',
  'footnote',
]);
// Commands without an argument that print words or a sign: shown as those. A Map, so a command named like an object's
// own property (\constructor) is no entry.
const PRINTED_COMMANDS = new Map<string, string>([
  ['ldots', '…'],
  ['dots', '…'],
  ['LaTeX', 'LaTeX'],
  ['TeX', 'TeX'],
  ['textendash', '–'],
  ['textemdash', '—'],
  ['alpha', 'α'],
  ['beta', 'β'],
  ['gamma', 'γ'],
  ['delta', 'δ'],
  ['epsilon', 'ε'],
  ['varepsilon', 'ε'],
  ['eta', 'η'],
  ['theta', 'θ'],
  ['lambda', 'λ'],
  ['mu', 'μ'],
  ['pi', 'π'],
  ['rho', 'ρ'],
  ['sigma', 'σ'],
  ['tau', 'τ'],
  ['phi', 'φ'],
  ['varphi', 'φ'],
  ['omega', 'ω'],
  ['Delta', 'Δ'],
  ['Sigma', 'Σ'],
  ['Omega', 'Ω'],
  // The multiplication sign is one of the glyphs the viewer keeps off its screens (docs/handbook/viewer.md §아이콘), so
  // a product reads as plain text does: `3 x 3`.
  ['times', 'x'],
  ['pm', '±'],
  ['le', '≤'],
  ['leq', '≤'],
  ['ge', '≥'],
  ['geq', '≥'],
  ['approx', '≈'],
  ['neq', '≠'],
  ['ne', '≠'],
  ['in', '∈'],
  ['cdot', '·'],
  ['infty', '∞'],
]);
// Control symbols that print their own character.
const ESCAPED_SYMBOLS = new Set(['%', '&', '#', '_', '$', '{', '}']);
// Control symbols that print a space or nothing visible (\, \; \: \! \  and \\).
const SPACING_SYMBOLS = new Set([',', ';', ':', '!', ' ', '\\']);

// The end (the index past its closing character) of the group that opens at text[start] with open and closes with
// close, nested groups counted; -1 when the text ends first.
function headGroupEnd(text: string, start: number, open: string, close: string) {
  let depth = 0;
  for (let index = start; index < text.length; index++) {
    const character = text[index];
    if (character === '\\') index++;
    else if (character === open) depth++;
    else if (character === close && --depth === 0) return index + 1;
  }
  return -1;
}
// The index past the optional arguments ([...]) that start right at text[start]; -1 when one is left open.
function headOptionsEnd(text: string, start: number) {
  let index = start;
  while (text[index] === '[') {
    index = headGroupEnd(text, index, '[', ']');
    if (index < 0) return -1;
  }
  return index;
}
// The first index from start that is no white space (text.length when the text ends first).
function headSkipSpace(text: string, start: number) {
  let index = start;
  while (index < text.length && /\s/.test(text[index])) index++;
  return index;
}
// Where the arguments of a command stand, from start (just past its name): end, the index past its optional arguments
// - read only when options is true, for a command that takes them - (start when it has none); next, the first index
// after them that is no white space (text.length when the text ends first); group, next when a braced argument opens
// there, else -1. TeX skips the white space after a command's name and between its arguments, and the head joins the
// source's lines with spaces, so `\citep [see] {a}` reads as `\citep[see]{a}`. Null when an optional argument is left
// open.
function headArguments(text: string, start: number, options: boolean) {
  let end = start;
  for (;;) {
    const next = headSkipSpace(text, end);
    if (!options || text[next] !== '[') return { end, next, group: text[next] === '{' ? next : -1 };
    end = headGroupEnd(text, next, '[', ']');
    if (end < 0) return null;
  }
}
// The words of LaTeX source text, as readableHead shows them; spaces are not yet folded.
function headWords(text: string): string {
  let out = '';
  for (let index = 0; index < text.length;) {
    const character = text[index];
    if (character === '~') {
      out += ' ';
      index++;
      continue;
    }
    if (character === '{' || character === '}' || character === '$') {
      index++;
      continue;
    }
    if (text.startsWith('---', index) || text.startsWith('--', index)) {
      const long = text.startsWith('---', index);
      out += long ? '—' : '–';
      index += long ? 3 : 2;
      continue;
    }
    if (text.startsWith('``', index) || text.startsWith("''", index)) {
      out += '"';
      index += 2;
      continue;
    }
    if (character !== '\\') {
      out += character;
      index++;
      continue;
    }
    const name = /^[A-Za-z@]+\*?/.exec(text.slice(index + 1)),
      symbol = text[index + 1];
    if (!name) {
      if (symbol === undefined) break; // a backslash the cut left at the end
      if (ESCAPED_SYMBOLS.has(symbol)) out += symbol;
      else if (SPACING_SYMBOLS.has(symbol)) out += ' ';
      index += 2;
      if (symbol === '\\') {
        // A line break's one optional space right after it (\\[2pt]) is no word; a bracket left open is the paragraph's.
        const end = text[index] === '[' ? headGroupEnd(text, index, '[', ']') : -1;
        if (end >= 0) index = end;
      }
      continue;
    }
    const command = name[0],
      bare = command.replace(/\*$/, ''),
      after = index + 1 + command.length,
      printed = PRINTED_COMMANDS.get(bare);
    if (printed !== undefined) {
      out += printed;
      index = after;
      continue;
    }
    const reference = REFERENCE_COMMANDS.has(bare) || bare === EQUATION_REFERENCE || CITATION_COMMAND.test(command),
      args = headArguments(
        text,
        after,
        reference || DROPPED_COMMANDS.has(bare) || SECOND_KEPT_COMMANDS.has(bare) || OPTION_COMMANDS.has(bare),
      );
    if (!args) break; // cut short inside an optional argument: nothing of the command is shown
    if (reference) {
      if (args.next >= text.length) break; // cut short before its keys
      if (args.group < 0) {
        index = args.end;
        continue;
      }
      const end = headGroupEnd(text, args.group, '{', '}');
      if (end < 0) break;
      const keys = text
        .slice(args.group + 1, end - 1)
        .split(',')
        .map((key) => key.trim())
        .filter(Boolean);
      if (CITATION_COMMAND.test(command)) out += '[' + keys.join(', ') + ']';
      else out += bare === EQUATION_REFERENCE ? '(' + keys.join(', ') + ')' : keys.join(', ');
      index = end;
      continue;
    }
    if (DROPPED_COMMANDS.has(bare)) {
      // Its one braced argument goes, with the options right after it (\begin{figure}[t]); a group after those is
      // the paragraph's own.
      if (args.group < 0) {
        if (args.next >= text.length) break;
        index = args.end;
        continue;
      }
      const end = headGroupEnd(text, args.group, '{', '}'),
        tail = end < 0 ? -1 : headOptionsEnd(text, end);
      if (tail < 0) break; // cut short inside its argument
      index = tail;
      continue;
    }
    if (SECOND_KEPT_COMMANDS.has(bare)) {
      if (args.group < 0) {
        index = args.end;
        continue;
      }
      // The first argument goes; the words' group after it starts where it opens, past any white space between the two.
      const end = headGroupEnd(text, args.group, '{', '}');
      if (end < 0) break;
      const words = headSkipSpace(text, end);
      index = text[words] === '{' ? words : end;
      continue;
    }
    // Any other command: the optional arguments of one that takes them (OPTION_COMMANDS) dropped, the words of a group
    // after it kept (the braces themselves are dropped as the loop meets them), nothing for a command with no group -
    // the space after it stays.
    index = args.group < 0 ? args.end : args.group;
  }
  return out;
}
// A lag row's head as the words it holds (see the top of this file), its runs of white space one space. Pure.
function readableHead(head: string) {
  return headWords(head).replace(/\s+/g, ' ').trim();
}
export { readableHead };
