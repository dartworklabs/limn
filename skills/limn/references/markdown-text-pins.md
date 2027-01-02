# Markdown and text pins

Both kinds are line pins of a document without pages: the page cell is `—`, you edit the location's `<file> L<lo>-L<hi>` in that file directly, and there is nothing to rebuild. A Markdown document's subsection has no `기준:` ("base") line either, because it is never built. To make a pin on such a document, send `POST <base>/api/pin?doc=<key>` with `file`, `lo`, `hi` and `note`, without a pick; a `page` you send is dropped.

## Markdown pins

The subsection's title ends with `— Markdown(쪽 없음)` ("Markdown (no pages)"). The viewer draws the edited source again within seconds. The range is a drawn block or a section:

| Range | What it covers |
| --- | --- |
| `md:paragraph`, `md:item`, `md:table`, `md:code`, `md:quote`, `md:html` | That block |
| `md:section` | From a heading to the line before the next heading of the same or a higher level |
| `md:front` | The YAML front matter at the top of the file, both `---` lines included. The request is about the document's metadata: edit those YAML lines (title, date, tags) and keep them valid YAML |
| `md:math` | Display math, from a line that opens with `$$` or `\[` to the line that closes it. Edit that TeX |

- **Math.** The viewer draws math with the bundled KaTeX, but a pin's `quote` on math is still the TeX as written, delimiters and backslashes included, not the drawn glyphs. Inline math (`$…$`, `\(…\)`) has no block of its own and stands in its `md:paragraph` or other block.
- **Images.** The viewer draws only images of the manuscript tree (a relative path, resolved against the `.md`'s own folder; a remote or `data:` image stays its alt text). A pin on an image is a line pin on its `![alt](path)` line: if the request is about the picture, change the image file the path names (or what makes it), not the line.
- **Links.** A relative link opens only another registered document (its `GET <base>/api/docs` `path`) or an image of the tree.

## Text pins

The subsection's title ends with `— 텍스트(쪽 없음)` ("text (no pages)"): a plain-text or source-code document (`.py`, `.bib`, `.yaml`, `.txt`, …; `GET <base>/api/docs` says kind `text`). The range is `lines`, `paragraph` (lines between blank lines) or `indent` (an indented block: from its header line to the end of the block, a closing `}`/`end`/`fi` line included).

**Line numbers can differ from your editor's.** Limn ends a line at LF, CRLF and a lone CR, as TeX does; a form feed, U+2028 or U+0085 is a character of its line. Past a lone CR (`GET <base>/api/source?doc=<key>` counts them in `line_ends`) its numbers differ from git's and from an editor's that counts LF alone, so count those before you edit by number.
