# Mermaid module worker

The browser loads only `GET /vendor/mermaid/worker.mjs`. The server supplies the committed file from the Python package.
It does not invoke Node or fetch code. The worker response restricts all fetches, including further module imports.
The page must start a fresh module worker per fence, terminate it on timeout or cancellation, and check and rebuild
the returned drawing from allowed SVG elements and attributes. Never insert the result as markup.

## Provenance and rebuild

[Mermaid 13.0.0](https://github.com/mermaid-js/mermaid) supplies five npm packages, all at that exact version.
`@mermaid-js/mermaid-base` supplies the public API. `@mermaid-js/core` and `@mermaid-js/shared` supply the shared
implementation. The only diagram plugins are `@mermaid-js/diagram-flowchart` and `@mermaid-js/diagram-sequence`.
The five MIT licenses are identical and reproduced in [LICENSE](LICENSE). The core package's full
[THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES) covers its ports from @braintree/sanitize-url and mermaid-ascii.
The bundler, [esbuild 0.28.2](https://github.com/evanw/esbuild), emits runtime helpers under its
[MIT license](esbuild.LICENSE). The npm tarball URLs and integrity digests are in the root package-lock.json.

From the repository or source distribution root with Node 22, run

```sh
npm ci --ignore-scripts
node tools/build_mermaid.mjs
node tools/build_mermaid.mjs --check
```

The entry is [tools/mermaid_worker.mjs](../../../../tools/mermaid_worker.mjs). The build checks every bundled input
against the five packages, rejects external imports and copies the notices unmodified. The root build and
build:check scripts also run these steps. [SHA256SUMS](SHA256SUMS) records the hashes of the worker and notices.

| File | Bytes |
| --- | ---: |
| worker.mjs | 786,258 |
| LICENSE | 1,089 |
| THIRD_PARTY_NOTICES | 2,994 |
| esbuild.LICENSE | 1,069 |

## Message contract

A worker created with the name `ready` first says `{ready: true}`: its code has arrived, and the time a drawing may take
counts from there. Under any other name it says nothing, since a page opened before an update takes its first reply for
the drawing's. The first message to it must contain only `{code: string}`. It replies once with `{svg: string}` or `{error: string}` and closes. The error values are `invalid`, `unsupported` and `limit`. The input limit is 16 KiB of UTF-8.
Mermaid also limits nodes and edges to 256 each, nesting to 32 and serialized SVG to 1,048,576 UTF-16 units.

Mermaid uses its built-in deterministic font metrics, SVG text and fixed paint values. HTML, image and interaction
plugins are absent. Configuration directives and front matter, menu actions, embedded diagrams, metadata blocks, links
and HTML other than a plain `<br/>` in a label are outside the accepted subset. The colours and lines a flowchart sets
(`classDef`, `class`, `style`, `linkStyle`) are read and left out of the drawing. The worker checks parsed statements
before layout. The output remains untrusted.
