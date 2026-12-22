# Figure pins

Two kinds of pin are about a figure: a pin of a **figure document** (a figure drawn by code, served as one PDF page per figure with an element map), and a manuscript pin on a figure placed in the manuscript.

## Reading a figure document's pin

A figure document always gets its own subsection in `pins.md`, whose title ends with `— 그림(요소 지도)` ("figure (element map)").

- The location is the drawing script's `<file> L<lo>-L<hi>`, the call that drew the element, and the range is the element kind (`el:MonthCell`, `figure` for the whole figure).
- The note starts with the element's name `«label»`. `공통 부품: <file>:<lo>-<hi>` ("shared part") after the note is the shared component's definition.
- A figure pin whose location is `쪽 N, 영역 …` ("page N, region …") has no code lines: the element was drawn without code (for example in a design file), or its script or the map could not be read. Work out the place in the figure repository from the page, the element name and the note; if the element comes from a design tool, report instead of editing. If you cannot find the place, do not close the pin; ask the human or report it.

## Editing a figure

1. **Edit the lines in the location column**, the call that drew the element. If the request is about a shared look - the element's `공통 부품` would change every figure that uses it - do not patch one figure. Ask the human: leave the pin open and reply on it with your question (`POST <base>/api/pins/<id>/reply`); do not close it.
2. **Re-render the figure in the figure repository** with its own command (e.g. `make figures`). When the instance owner set a build command for that figure document, the server also renders it after pulling the merged change. Limn watches the PDF and its map and imports them by itself, so the re-render is what makes the human see the fixed figure.
3. **Update the copies together.** If the same figure also has copies in a design tool (for example Figma) or as a graphic file of the manuscript, update them with the command the figure repository provides; do not patch the copies one by one. If a copy in the design tool shows edits made by hand, do not overwrite it; report it.
4. **Commit before you close the pin**: the `changes` and `ref` you send when closing need that commit.
5. **Expect a slow close.** A close into review with a `ref` on a figure or view-only PDF document can wait up to 30 seconds for the pull and import. A configured figure build adds up to the instance's build timeout.
6. **Verify the publication separately.** The close can succeed while the old version is still served. A response that includes `publication` reports the local figure as `current`, `pending` or `unknown`. Verify the figure in the viewer, or fetch its served PDF and compare it to the expected result, before reporting publication. If it is still pending or you cannot verify it, give that status alongside the review state.

## A manuscript pin on a placed figure

A manuscript pin whose range is `env:figure` or `env:figure*` has only the tex lines around the `\includegraphics` as its location. If that figure is also in a figure document, carry the pin's box into the figure's coordinates and find the element: a figure placed at its natural size carries over 1:1. Use the figure repository's tool for this if it has one; otherwise find the same place in the figure document from the page, the box and the note. Then edit as for a figure pin. For a figure that no figure document holds (a data plot, say), the tex lines are the location.

## Comments left in a design tool

Limn does not read comments left in a design tool (for example Figma). If the figure repository has a tool that reads them and turns them into figure elements, treat its answers like figure pins. The personal token that tool uses is stored by the human; do not take it or print it ([operations.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/operations.md) §그림 문서와 다른 사본, "figure documents and their other copies").
