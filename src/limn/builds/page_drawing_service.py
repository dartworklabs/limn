"""The page images of a PDF: poppler's processes, the pages each draws, and the time all of them have."""

import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Sequence, Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

from limn.builds import png_parse
from limn.builds.file_identity_queries import tool_token
from limn.builds.pdf_page_parse import page_digests
from limn.builds.values import PagesDrawn
from limn.platform.pdf import page_report, paper_areas, special_pages
from limn.platform.tool_route import route_of, run_tool
from limn.runtime.documents import DrawnPages

RENDER_WORKERS_MAX = 8  # pdftoppm processes one render runs at once, at most
RENDER_TIMEOUT_S = 600  # one render's whole budget; each page gets what is left of it
# In a PDF of more than RUN_FROM pages one pdftoppm draws RUN_PAGES neighbours. Before it draws anything it walks the
# PDF's pages up to the one it is asked for, so in a book the start of a process costs up to twice the page itself.
# A shorter document starts fast and keeps a process per page, which spreads its pages over the processors better.
RUN_FROM = 100
RUN_PAGES = 4
RUN_BYTES = 32 << 20  # what the images of one run may take in memory; a larger page is drawn on its own
LOOKED_AT_MAX = 128 << 20  # a larger PDF is not read for what its pages show: every page of it is drawn
PART_DIR_RE = re.compile(r"\.pages-.*\.part")  # a page folder being drawn: no client may ask for it (valid_build_name)


def available_cpus() -> int:
    """The CPUs this process may run on: its affinity set where the platform has one (Linux - a container or a
    taskset narrows it), else os.cpu_count(), and one when neither is known.

    os.sched_getaffinity is looked up when called, not named statically: macOS and Windows lack it, and typeshed
    declares it only for the other platforms, so a static reference fails the type check as macOS while the Linux
    run passes."""
    affinity: Callable[[int], set[int]] | None = getattr(os, "sched_getaffinity", None)
    try:
        if affinity is not None:
            return max(1, len(affinity(0)))
    except (AttributeError, OSError):
        pass
    return os.cpu_count() or 1


def render_workers() -> int:
    """How many pages one render draws at once: min(RENDER_WORKERS_MAX, available_cpus())."""
    return min(RENDER_WORKERS_MAX, available_cpus())


def _last_line(err: bytes) -> str:
    """A tool's last non-empty stderr line, for a failure's detail ("" when it said nothing)."""
    lines = err.decode("utf-8", "replace").strip().splitlines()
    return lines[-1].strip()[:200] if lines else ""


def count_pages(pdf: Path, timeout: float) -> tuple[int, bytes] | str:
    """The number of pages pdfinfo reads in pdf, with its report (page_report), or why there is none (a detail for
    PagesNotRendered render)."""
    try:
        r = page_report(pdf, timeout)
    except FileNotFoundError:
        return "pdfinfo not found"
    except subprocess.TimeoutExpired:
        return "pdfinfo timed out"
    if r.returncode != 0:
        return "pdfinfo exit %d: %s" % (r.returncode, _last_line(r.stderr))
    m = re.search(rb"^Pages:\s+(\d+)\s*$", r.stdout, re.MULTILINE)
    if m is None:
        return "pdfinfo gave no page count"
    n = int(m.group(1))
    return (n, r.stdout) if n else "the PDF has no pages"


def draw_page(pdf: Path, page: int, dpi: int, dest: Path, deadline: float, cropped: bool = False) -> str | None:
    """Draw page `page` of pdf at dpi with its own pdftoppm (a PPM on stdout) and write it to dest as a PNG
    (limn.builds.png_parse): its whole paper, or its CropBox when it is cropped (limn.platform.pdf.PageBoxes) - what the
    viewer's pdf.js shows. None when the page is written; otherwise why not (the page, and pdftoppm's last message)."""
    left = deadline - time.monotonic()
    if left <= 0:
        return _out_of_time(page)
    try:
        part = ["-cropbox"] if cropped else []
        r = run_tool(
            ["pdftoppm", "-r", str(dpi), "-f", str(page), "-l", str(page), "-singlefile", *part, str(pdf)], left
        )
    except FileNotFoundError:
        return "pdftoppm not found"
    except subprocess.TimeoutExpired:
        return _out_of_time(page)
    if r.returncode != 0:
        return "page %d: pdftoppm exit %d: %s" % (page, r.returncode, _last_line(r.stderr))
    return _keep_page(r.stdout, page, dpi, dest)


def _out_of_time(page: int) -> str:
    """What is said when the render's time ended at page: the limit, and what shortens the drawing."""
    return "%d쪽에서 쪽 그림의 시간 한도(%d초)가 끝났습니다. 서버를 시작할 때 --dpi 를 낮추면 빨리 그립니다." % (
        page,
        RENDER_TIMEOUT_S,
    )


def _keep_page(image: bytes | memoryview, page: int, dpi: int, dest: Path) -> str | None:
    """Write the PPM pdftoppm drew of page to dest as a PNG; None when it is written, otherwise why not."""
    img = png_parse.parse_ppm(image)
    if img is None:
        return "page %d: pdftoppm wrote no PPM image" % page
    try:
        dest.write_bytes(png_parse.png_from_ppm(img, dpi))
    except OSError as e:
        return "page %d: %s" % (page, e)
    return None


def draw_run(pdf: Path, run: range, dpi: int, deadline: float, cropped: bool) -> list[memoryview] | None:
    """The images of the neighbouring pages of run, drawn by one pdftoppm as draw_page has each drawn, or None when it
    did not draw every one of them. It says no page then: draw_page asked for each tells which cannot be drawn."""
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    part = ["-cropbox"] if cropped else []
    first, last = str(run[0]), str(run[-1])
    try:
        r = run_tool(["pdftoppm", "-r", str(dpi), "-f", first, "-l", last, *part, str(pdf)], left)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return png_parse.split_ppms(r.stdout, len(run)) if r.returncode == 0 else None


def drawn_now(pdf: Path, folder: str, dpi: int) -> DrawnPages:
    """What a render of pdf at dpi into the page folder named `folder` is about to draw, and with what: the pdftoppm of
    this moment, or the route it is sent through. A PDF past LOOKED_AT_MAX shows nothing that is known."""
    shows = page_digests(pdf.read_bytes()) if pdf.stat().st_size <= LOOKED_AT_MAX else ()
    return DrawnPages(folder, (dpi, tool_token("pdftoppm"), route_of("pdftoppm")), shows)


def same_pages(now: DrawnPages, last: DrawnPages | None, folders: Path) -> list[Path | None]:
    """For each page of the render `now`, the image that shows the same, drawn alike by the render `last` into its page
    folder in `folders`; None for a page to be drawn. A page counts wherever it stood then."""
    if last is None or last.drawn_by != now.drawn_by:
        return [None] * len(now.shows)
    width = len(str(len(last.shows)))
    images = {
        shown: folders / last.folder / ("page-%0*d.png" % (width, page)) for page, shown in enumerate(last.shows, 1)
    }
    return [None if shown is None else images.get(shown) for shown in now.shows]


def _took_over(image: Path | None, dest: Path) -> bool:
    """Whether dest is now a second name of image, a page image that nobody writes to any more. Not when there is none,
    and not where the disk gives no file a second name."""
    if image is None:
        return False
    try:
        os.link(image, dest)
    except OSError:
        return False
    return True


def page_runs(pages: Iterable[int], n: int, report: bytes, cropped: AbstractSet[int], dpi: int) -> list[range]:
    """`pages` of a PDF of n, in rising order, as the runs one pdftoppm draws each: a page a run up to RUN_FROM pages in
    the PDF; past that up to RUN_PAGES neighbours that are all cropped or all not and whose images take RUN_BYTES
    together at the most. A page whose size the report does not tell is a run of its own."""
    if n <= RUN_FROM:
        return [range(page, page + 1) for page in pages]
    areas = paper_areas(report)
    runs: list[range] = []
    held = 0.0
    for page in pages:
        size = areas[page] * (dpi / 72) ** 2 * 3 if page in areas else float(RUN_BYTES)
        run = runs[-1] if runs else range(0)
        if (
            page == run.stop
            and len(run) < RUN_PAGES
            and held + size <= RUN_BYTES
            and (page in cropped) == (run[0] in cropped)
        ):
            runs[-1], held = range(run.start, page + 1), held + size
        else:
            runs.append(range(page, page + 1))
            held = size
    return runs


def draw_pages(
    pdf: Path,
    folder: Path,
    dpi: int,
    workers: int,
    on_drawn: Callable[[PagesDrawn], None] | None = None,
    on_report: Callable[[bytes], None] | None = None,
    same: Sequence[Path | None] = (),
) -> str | None:
    """Draw every page of pdf into folder as page-<n>.png, n zero-padded to the page count's digits as
    `pdftoppm -png` names them, with at most `workers` pdftoppm processes at once, page 1 first. None when every page
    is written; otherwise the first failure's detail - the pages not yet started are not drawn. A process draws one page
    or, in a long PDF, a few neighbours (page_runs); where such a run fails its pages are drawn one at a time. same names
    for each page an image that shows it already (same_pages): such a page is not drawn, its image gets a second name.

    on_drawn, when given, hears the count: once pdfinfo has counted n pages PagesDrawn of those that need no drawing,
    then one more for each page written, in the order pages finish. The calls are serialized, so the counts it hears
    only grow; a PDF without a page count gets none, and a failed page stops them short of n. on_report, when given,
    gets the pdfinfo report the pages were counted in (page_report)."""
    deadline = time.monotonic() + RENDER_TIMEOUT_S
    counted = count_pages(pdf, max(0.001, deadline - time.monotonic()))
    if isinstance(counted, str):
        return counted
    n, report = counted
    if on_report is not None:
        on_report(report)
    cropped = {page for page, boxes in special_pages(report).items() if boxes.cropped}
    width = len(str(n))
    stop = threading.Event()
    counting = threading.Lock()
    names = {page: folder / ("page-%0*d.png" % (width, page)) for page in range(1, n + 1)}
    known = same if len(same) == n else [None] * n
    missing = [page for page, image in enumerate(known, 1) if not _took_over(image, names[page])]
    drawn = n - len(missing)
    if on_drawn is not None:
        on_drawn(PagesDrawn(drawn, n))

    def one(page: int, image: memoryview | None) -> str | None:
        """Keep one page's image, drawing it when there is none, unless another page already failed, and count it once
        written."""
        nonlocal drawn
        if stop.is_set():
            return None
        dest = names[page]
        if image is None:
            why = draw_page(pdf, page, dpi, dest, deadline, page in cropped)
        else:
            why = _keep_page(image, page, dpi, dest)
        if why is not None:
            stop.set()
            return why
        with counting:
            drawn += 1
            if on_drawn is not None:
                on_drawn(PagesDrawn(drawn, n))
        return None

    def several(run: range) -> str | None:
        """Draw the pages of one run; the first failure's detail when one of them cannot be drawn."""
        together = len(run) > 1 and not stop.is_set()
        images = draw_run(pdf, run, dpi, deadline, run[0] in cropped) if together else None
        for page, image in zip(run, images or repeat(None), strict=False):
            why = one(page, image)
            if why is not None:
                return why
        return None

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(several, run) for run in page_runs(missing, n, report, cropped, dpi)]
        failures = [why for why in (f.result() for f in futures) if why is not None]
    return failures[0] if failures else None
