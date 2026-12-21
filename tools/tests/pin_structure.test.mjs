// Historical source evidence for PDF pin navigation.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { matchStructure, structureBlocks } from '../../src/limn/viewer/js/pins/rules-structure.ts';

const tex = String.raw;
const floatPin = {
  kind: 'env:figure*',
  lo: 30,
  hi: 33,
  anchor: { head: tex`\begin{figure*}[t]`, tail: tex`\end{figure*}` },
};
const old = [
  floatPin.anchor.head,
  tex`\includegraphics[width=\linewidth]{./plots/source.pdf}`,
  tex`\caption{Training data}\label{fig:source}`,
  floatPin.anchor.tail,
];
const other = [floatPin.anchor.head, tex`\label{fig:other}`, floatPin.anchor.tail];

test('a label tracks a float through edits, reordering and a change of column span', () => {
  const next = [
    tex`\begin{figure}`,
    tex`\includegraphics{revised.pdf}`,
    tex`\caption{Testing}\label{fig:source}`,
    tex`\end{figure}`,
  ];
  for (let k = 0; k < 12; k++) {
    const before = Array(k).fill(other).flat();
    const rows = [
      ...before,
      ...next,
      ...Array(11 - k)
        .fill(other)
        .flat(),
    ];
    const lo = 101 + before.length;
    assert.deepEqual(matchStructure(floatPin, rows, 101, old), { lo, hi: lo + 3, evidence: 'label' });
    assert.equal(matchStructure(floatPin, rows, 101), null);
    assert.equal(matchStructure(floatPin, [...rows, ...next], 101, old), null);
  }
});

test('file identity uses directory names and explicit rename evidence', () => {
  const next = [floatPin.anchor.head, tex`\includegraphics{files/new.pdf}`, floatPin.anchor.tail];
  const otherName = [floatPin.anchor.head, tex`\includegraphics{other/source.pdf}`, floatPin.anchor.tail];
  assert.equal(matchStructure(floatPin, [...next, ...otherName], 20, old), null);
  assert.deepEqual(
    matchStructure(floatPin, [...next, ...otherName], 20, old, new Map([['plots/source.pdf', 'files/new.pdf']])),
    { lo: 20, hi: 22, evidence: 'asset' },
  );
});

test('a multiline caption matches without the label or file, but a repeated caption cannot identify a float', () => {
  const revised = [floatPin.anchor.head, tex`\caption[Short]{Training`, tex`\textbf{data}}`, floatPin.anchor.tail];
  assert.deepEqual(matchStructure(floatPin, [...other, ...revised], 8, old), { lo: 11, hi: 14, evidence: 'caption' });
  assert.equal(matchStructure(floatPin, [...revised, ...revised], 8, old), null);
});

test('labels stay attached to their own environment and ignore comments and verbatim examples', () => {
  const table = [
    tex`\begin{table}% \label{tab:bad}`,
    tex`\begin{tabular}{cc}`,
    tex`x & y`,
    tex`\end{tabular}`,
    tex`\label{tab:ok}\end{table}`,
  ];
  const rows = [tex`\begin{verbatim}`, ...table, tex`\end{verbatim}`, ...table];
  assert.deepEqual(matchStructure({ kind: 'env:table' }, rows, 1, table), { lo: 8, hi: 12, evidence: 'label' });
  assert.deepEqual(structureBlocks(rows, 1).find((b) => b.kind === 'table')?.labels, ['tab:ok']);
  assert.equal(matchStructure(floatPin, table, 1, old), null);
  assert.equal(matchStructure({ kind: 'env:table' }, table.slice(0, -1), 1, table), null);
});

test('equation labels are independent of math formatting and a changed display environment', () => {
  const now = [tex`\begin{align*}`, tex`a & = b \label{eq:train}`, tex`\end{align*}`];
  const previous = [tex`\begin{equation} x = y \label{eq:train} \end{equation}`];
  assert.deepEqual(matchStructure({ kind: 'env:equation' }, now, 5, previous), { lo: 5, hi: 7, evidence: 'label' });
});

test('Typst figure and equation labels survive edits, comments and nested parentheses', () => {
  const rows = [
    '// #figure(image("else.pdf")) <fig:flow>',
    '#figure(',
    ' image("img/(notes).svg"),',
    ' caption: [실험 결과 분석],',
    ') <fig:flow>',
    '$ x = y $ <eq:trial>',
  ];
  const p = { via: 'typst' };
  assert.deepEqual(matchStructure(p, rows, 11, ['#figure(image("a.pdf")) <fig:flow>']), {
    lo: 12,
    hi: 15,
    evidence: 'label',
  });
  assert.deepEqual(matchStructure(p, rows, 11, ['$ a+b $ <eq:trial>']), { lo: 16, hi: 16, evidence: 'label' });
  assert.deepEqual(structureBlocks(rows, 11)[0].assets, ['img/(notes).svg']);
});

test('source text can identify a unique surviving passage but not a boilerplate wrapper', () => {
  const text = 'The temperature was lower after rainfall.';
  const pin = { anchor: { head: text, tail: text } };
  assert.deepEqual(matchStructure(pin, ['prose', text], 15), { lo: 16, hi: 16, evidence: 'anchor' });
  assert.equal(matchStructure(pin, [text, text], 15), null);
  assert.equal(matchStructure(floatPin, other, 1), null);
  assert.equal(matchStructure(floatPin, Array(513).fill(''), 1, old), null);
  assert.equal(matchStructure(floatPin, [...old, 'x'.repeat(131073)], 1, old), null);
});

test('Typst percentages, next-line labels and bracket bodies do not truncate a figure', () => {
  const rows = [
    '#figure(caption: [Control])[',
    '  #image("img/control.svg", width: 85%)',
    ']',
    '<plot:control>',
    '#figure(image("other.svg", width: 45%)) <plot:other>',
  ];
  assert.deepEqual(matchStructure({ via: 'typst' }, rows, 50, ['#figure(image("first.svg")) <plot:control>']), {
    lo: 50,
    hi: 53,
    evidence: 'label',
  });
  assert.deepEqual(
    structureBlocks(rows, 50).map((b) => b.assets),
    [['img/control.svg'], ['other.svg']],
  );
});

test('an unlabeled theorem may follow its unique body across line wrapping', () => {
  const before = [tex`\begin{theorem}`, 'There is no finite', 'maximal element.', tex`\end{theorem}`];
  const after = [tex`\begin{theorem}`, 'There is no finite maximal element.', tex`\end{theorem}`];
  assert.deepEqual(matchStructure({ kind: 'env:theorem' }, after, 50, before), { lo: 50, hi: 52, evidence: 'content' });
  assert.equal(matchStructure({ kind: 'env:theorem' }, [...after, ...after], 50, before), null);
});

test('mismatched or excessive input cannot yield a location', () => {
  assert.deepEqual(structureBlocks([tex`\begin{figure}\end{table}`], 1), []);
  assert.deepEqual(structureBlocks([tex`\begin{figure}\end{figure}`.repeat(1000)], 1), []);
  assert.equal(matchStructure(floatPin, old, Number.MAX_SAFE_INTEGER, old), null);
});

test('different labels from the same old block pointing to separate structures are ambiguous', () => {
  const multi = [floatPin.anchor.head, tex`\label{fig:source}\label{fig:other}`, floatPin.anchor.tail];
  assert.equal(matchStructure(floatPin, [...old, ...other], 1, multi), null);
});

test('math commands distinguish similar displays and short optional placement flags are never anchors', () => {
  const left = [tex`\begin{equation}`, tex`a+b+c+d+e+f+g+\lambda`, tex`\end{equation}`];
  const right = [left[0], tex`a+b+c+d+e+f+g+\gamma`, left[2]];
  assert.equal(matchStructure({ kind: 'env:equation' }, right, 1, left), null);
  assert.deepEqual(matchStructure({ kind: 'env:equation' }, [...right, ...left], 1, left), {
    lo: 4,
    hi: 6,
    evidence: 'content',
  });
});

test('a caption fragment from an old quote can identify a unique figure even with bare TeX wrappers', () => {
  const pin = { ...floatPin, quote: 'Training data' };
  assert.deepEqual(matchStructure(pin, [...old, ...other], 12), { lo: 12, hi: 15, evidence: 'caption' });
  assert.equal(matchStructure(pin, [...old, ...old], 12), null);
});

test('malformed Typst delimiters cannot supply a label', () => {
  assert.deepEqual(structureBlocks(['#figure(image("foo")] <plot>'], 10), []);
});
