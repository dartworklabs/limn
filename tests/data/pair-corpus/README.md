# Translation pair test corpus

Material for the paragraph alignment of translation pair documents (`src/limn/pins/pairing/`). Every text here is
invented for these tests: the bathhouse, the heat pump, the numbers, the citation keys and the authors are made up and
taken from no paper.

## `made-up/`

`paper_kr.tex` (the source) and `paper_en.tex` (its translation) are one short paper in two languages, one paragraph
per line, both main files in one folder on purpose (two LaTeX documents that share a folder).

What each part is for:

| Part | Where (source block → translation block) | What it checks |
| --- | --- | --- |
| Six section headings, two subsections | 2, 10, 11, 16, 22, 26, 30, 33 | Heading blocks with their level; three carry a `\label`, the rest pair only by what lies under them |
| Eight `\label`s: three sections, two equations, two figures, a table | 2, 10, 22; 18, 20; 13, 27; 15 | Label pairs; the figures and the table float, so they pair but anchor nothing |
| `\cite`, `\ref`, `\eqref` keys, inline math, numbers with units | throughout | What survives translation |
| An `abstract` | 1 → 1 | A wrapper makes no block; its inside is split like the body |
| An `itemize` of three items | 7, 8, 9 → 6, 7, 8 | Each `\item` starts a block; the list's own lines belong to none |
| A paragraph only the source has | 5 | A group with an empty translation side |
| A paragraph the translation splits in two | 28 → 27, 28 | The second half holds most of the source paragraph and the first half's keys are in it too: one group (the absorb rule) |
| Two neighbouring paragraphs with no formula, number or key | 31, 32 → 31, 32 | Nothing evidences them: they may only end in a group |

`expected.json` is what a person read and holds true, by position in each document's block sequence: `pairs` are the
one-to-one pairs (`[source block, translation block]`), `groups` the places where only a group is true
(`[[source blocks], [translation blocks]]`). A one-to-one pair the alignment makes must be in `pairs`; the alignment
may leave a true pair in a group, never pair two blocks that are not each other's translation.

## Baseline of the prototype

The rules of the design (spec §3) were first measured with a prototype outside the repository. On `made-up/` it reads
35 source blocks and 35 translation blocks and makes 26 one-to-one pairs: 8 by label (5 in order, 3 floats set aside)
and 18 by tokens. The rest are 4 groups, one of them one block and one block.
