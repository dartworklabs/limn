# PDF.js (vendored)

The Mozilla PDF.js build the viewer uses to draw the manuscript PDF as vectors. The viewer runs inside a private network, so it does not use an external CDN; the server serves these files itself at `GET /vendor/pdfjs/<file>`. The endpoint contract is in [docs/handbook/api.md](../../../../docs/handbook/api.md).

| Item | Value |
| --- | --- |
| Package | `pdfjs-dist@6.5.438` (npm `latest`, published 2026-11-01, build `0a4153349`) |
| Obtained by | `npm pack pdfjs-dist@6.5.438` → the two files from `package/legacy/build/`, plus `package/LICENSE` |
| tarball sha256 | `7461aefcd27c4ef0dd76f9ca5760f09466eb6b3f934432670c12132e7b3d6faa` |
| License | Apache-2.0 — [`LICENSE`](LICENSE) (unmodified) |

| File | Bytes | sha256 |
| --- | ---: | --- |
| `pdf.min.mjs` | 537,769 | `522ad2c83bc8a0010e7f0cc60d0892b77c8d2bf2c9702dc12288311d94270f42` |
| `pdf.worker.min.mjs` | 1,327,591 | `b4c8353ded0d88d2e2009574a29eb4e0c3ff7e942ecdf51ef5f71566a9667f31` |
| `LICENSE` | 10,174 | `0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594` |

## Why only these two files

- **The `legacy` build.** The default 6.x build calls recent built-ins such as `Map.prototype.getOrInsertComputed` without polyfills and stops right after loading on slightly older mobile browsers. `legacy` carries those polyfills; the two files together are about 110 KB larger.
- **No `cmaps/`, `standard_fonts/` or `wasm/` (measured 2026-09-23).**
  - All 148 fonts of the test manuscript (pdfTeX, 28 pages) were embedded Type 1 subsets (`pdffonts` `emb` column all `yes`, Hangul included). With no non-embedded standard-14 fonts, `standard_fonts` is not needed; with no CID fonts, `cmaps` is not needed.
  - There were no raster images (`pdfimages -list`: 0), so the JPEG 2000 decoder (`wasm/openjpeg`) is never used. The viewer loads PDF.js with `useWasm:false`, so it does not fetch wasm.
  - Adding all three would add about 4 MB.
- **What the missing files cost.** A manuscript with a JPEG 2000, JBIG2 or fax-coded picture (their decoders are in `wasm/`, also as plain JavaScript in `*_nowasm_fallback.js`) or with a font that names a predefined CJK character map (`cmaps/`) is drawn without it, and PDF.js reports the page as drawn. The viewer compares each page with the server's picture of it and leaves that picture in place where something is missing ([viewer.md](../../../../docs/handbook/viewer.md) §벡터 렌더링). The comparison PDF of a change and the reference preview have no such picture and show the page without it.
- For manuscripts with non-embedded fonts, PDF.js substitutes system fonts. Glyph shapes may differ slightly but positions stay at the PDF coordinates. If that is a problem, add `standard_fonts/` to this directory and enable the viewer's `standardFontDataUrl`.

## Updating

1. `npm pack pdfjs-dist@<new version>`, then overwrite `legacy/build/pdf.min.mjs`, `legacy/build/pdf.worker.min.mjs` and `LICENSE`.
2. Update the version, sizes and sha256 values in the tables above.
3. Change `PDFJS_VERSION` in `src/limn/viewer/assemble.py`. It is also the `?v=` value that busts the browser cache.
4. The regression tests (`VendorPdfjs`) check that `pdfjsVersion` in the file headers equals `PDFJS_VERSION`.
5. `src/limn/viewer/tests/test_vendor_pdfjs_types.py` loads the new build and checks the viewer's declaration of it (`src/limn/viewer/types/pdfjs.d.ts`) member by member. Fix the declaration where it fails, and read the build's own declarations (`types/src/display/api.d.ts` in the npm package) for a member the viewer starts to call.
