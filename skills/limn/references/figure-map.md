# Writing a figure document: the PDF and its element map

For a figure repository that Limn should show as a **figure document**, so that a pin on a drawn element gives the lines of the script that drew it. The repository writes two files each time it renders: one PDF with a figure on each page, and an element map beside it, a JSON file whose name ends in `.limnmap.json`. Limn imports the pair by itself within seconds of a render.

Every field, its limits and the order of the checks: [api.md](https://github.com/dartworklabs/limn/blob/main/docs/handbook/api.md) §그림 요소 지도 ("figure element map"). **One broken entry refuses the whole map**, so write it from code, not by hand.

## What each element says

| Field | Write |
| --- | --- |
| `id` | A name that means the same element after every render, built from what the element *is*: `F1/winter/xlabel`. Never a counter such as `ax0`: when a panel is put before it, every pin on `ax0` moves to the new panel and nothing says so. Unique in the whole map |
| `parent` | The id of the element around it, on the same page. Only the page's root has none: its id is the page's `figure`, its `frac` `[0, 0, 1, 1]` |
| `frac` | `[x, y, width, height]` as shares of the page, from the **top left**. Clip it to the page. A straight line may have no width or no height, not neither (Limn 0.8.2 and older refuse both: give a line some thickness there) |
| `src` | The call that drew the element: `file`, and its first and last line `lo` and `hi`. `file` is relative to the **document's folder**, not to the map |
| `label`, `part` | The names people see: what it says or shows (`Office`), and what kind of thing it is (`LegendEntry`) |

Give an element to each thing a person would point at: panels, axis labels, legend entries, lines, bars, notes. Pins follow the `id`. A pin whose element is gone says `요소 잃음` ("element lost").

## Recipe

Standard library only. `frac` takes a box in the drawing's units from the bottom left, as matplotlib's `artist.get_window_extent()` gives it after `fig.canvas.draw()`; for boxes measured from the top, as in a browser, leave out the two `height -`. Measure on the page size that is saved: `bbox_inches="tight"` crops the page and moves every box.

```python
import hashlib
import json
import os
from pathlib import Path


def frac(x0, y0, x1, y1, width, height):
    """The box of an element on a page of this size, clipped to the page."""
    left, right = (min(max(x / width, 0.0), 1.0) for x in (x0, x1))
    top, bottom = (min(max((height - y) / height, 0.0), 1.0) for y in (y1, y0))
    if right == left and bottom == top:
        raise ValueError("the element is not on the page: leave it out of the map")
    return [left, top, right - left, bottom - top]


def write_figures(map_path, pdf, pages):
    """Write the PDF's bytes first and the map last, in one step, so that Limn never sees half a pair."""
    map_path = Path(map_path)
    pdf_path = map_path.with_name(map_path.name.replace(".limnmap.json", ".pdf"))
    pdf_path.write_bytes(pdf)
    figure_map = {
        "format": "limn-figure-map/1",
        "pdf": pdf_path.name,  # relative to the map
        "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
        "pages": pages,  # [{"page": 1, "figure": "F1", "title": "...", "elements": [...]}, ...]
    }
    scratch = map_path.with_name(map_path.name + ".tmp")
    scratch.write_text(json.dumps(figure_map, ensure_ascii=False), encoding="utf-8")
    os.replace(scratch, map_path)
```

## Opening it, and when it does not appear

- **Name the document's folder when the map is in a subfolder**: `--doc 'fig=Figures:figs::out/figures.limnmap.json'`. The part before `::` is the folder that `src.file` is relative to, and the map's path is relative to that folder. Without `::` the folder is the map's own, a script outside it is not read, and its elements give an area instead of lines.
- **The page keeps the last good render when a map is refused**, and the viewer does not say so. The server's output does: `not imported (map_rejected: bad_frac: pages[0].elements[7].frac … (element 'F1/winter/limit'))`. That is the terminal of `limn serve`, or `journalctl --user -u limn@<name>` for an instance. With a build command the same text is in `log_tail` of `GET <base>/api/build?doc=<key>&log=1`.
- `pdf_mismatch` means the PDF is not the one the map was written for: render again and let the map be the last file written.
- **Check it once**: open the document, drag over a small element, and see that the panel names it and the lines that drew it.
- To let Limn render, see [serving.md](serving.md) §Several documents and other options, "Figures whose renders are not committed".
