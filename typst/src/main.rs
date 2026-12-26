//! Produce a PDF and line geometry from the same offline Typst compilation.
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    env, fs,
    ops::Range,
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
    time::{SystemTime, UNIX_EPOCH},
};
use typst::{
    Library, LibraryExt, World, WorldExt,
    diag::{FileError, FileResult, SourceDiagnostic},
    foundations::{Bytes, Datetime, Duration},
    layout::{Abs, Frame, FrameItem, Point, Transform},
    syntax::{FileId, RootedPath, Source, Span, SyntaxNode, VirtualPath, VirtualRoot},
    text::{Font, FontBook},
    utils::LazyHash,
};
use typst_layout::PagedDocument;

struct Project {
    main: FileId,
    now: i64,
    zone: OnceLock<i64>,
    inputs: Mutex<BTreeSet<String>>,
    library: LazyHash<Library>,
    book: LazyHash<FontBook>,
    fonts: Vec<Face>,
    sources: HashMap<FileId, Source>,
    assets: HashMap<FileId, Bytes>,
}

/// Only project-relative names in this immutable snapshot can be resolved.
fn file_id(name: &str) -> FileId {
    RootedPath::new(VirtualRoot::Project, VirtualPath::new(name).unwrap()).intern()
}

/// The day a number of seconds after the start of 1970 falls on.
fn date_at(seconds: i64) -> Option<Datetime> {
    let days = seconds.div_euclid(24 * 60 * 60);
    Some(Datetime::from_ymd(1970, 1, 1)? + Duration::construct(0, 0, 0, days, 0))
}

/// How far a zone written as `date +%z` writes it (+0930) is ahead of UTC, in seconds.
fn zone_seconds(text: &str) -> Option<i64> {
    let (sign, digits) = match text.trim().split_at_checked(1)? {
        ("+", digits) => (1, digits),
        ("-", digits) => (-1, digits),
        _ => return None,
    };
    let (hours, minutes) = digits.split_at_checked(2)?;
    Some(sign * (hours.parse::<i64>().ok()? * 60 + minutes.parse::<i64>().ok()?) * 60)
}

/// This machine's zone, or UTC when `date` does not say it: the standard library knows no time zones.
fn local_zone() -> i64 {
    std::process::Command::new("date")
        .arg("+%z")
        .output()
        .ok()
        .and_then(|said| zone_seconds(&String::from_utf8_lossy(&said.stdout)))
        .unwrap_or(0)
}

impl World for Project {
    fn library(&self) -> &LazyHash<Library> {
        &self.library
    }
    fn book(&self) -> &LazyHash<FontBook> {
        &self.book
    }
    fn font(&self, i: usize) -> Option<Font> {
        self.fonts.get(i)?.load()
    }
    fn main(&self) -> FileId {
        self.main
    }
    fn today(&self, offset: Option<Duration>) -> Option<Datetime> {
        let ahead = offset.map(|o| o.seconds() as i64);
        date_at(self.now + ahead.unwrap_or_else(|| *self.zone.get_or_init(local_zone)))
    }
    fn source(&self, id: FileId) -> FileResult<Source> {
        self.record(id);
        self.sources
            .get(&id)
            .cloned()
            .ok_or_else(|| self.unread(id))
    }
    fn file(&self, id: FileId) -> FileResult<Bytes> {
        self.record(id);
        self.assets.get(&id).cloned().ok_or_else(|| self.unread(id))
    }
}

impl Project {
    /// The line, from 0, that byte `at` of a file stands on: in a Typst source, or in a data file such as a bibliography.
    fn line_of(&self, id: FileId, at: usize) -> Option<usize> {
        match self.sources.get(&id) {
            Some(source) => source.lines().byte_to_line(at),
            None => {
                let file = self.assets.get(&id)?;
                // The CSV reader puts a row's start between the CR and the LF before it.
                let inside = at > 0 && file.get(at - 1..=at) == Some(b"\r\n");
                file.lines().ok()?.byte_to_line(at + usize::from(inside))
            }
        }
    }

    /// Where the compiler found what it says, as file:line. None when it names no file, as for a layout that does not settle.
    fn place(&self, said: &SourceDiagnostic) -> Option<String> {
        let id = said.span.id()?;
        let row = self
            .range(said.span)
            .and_then(|range| self.line_of(id, range.start))
            .unwrap_or(0);
        Some(format!("{}:{}", id.vpath().get_without_slash(), row + 1))
    }

    /// Why a file the manuscript names cannot be given: the build error the author reads.
    fn unread(&self, id: FileId) -> FileError {
        let name = id.vpath().get_without_slash();
        if matches!(id.root(), VirtualRoot::Package(_)) {
            FileError::Other(Some("Limn downloads no packages".into()))
        } else if !self.assets.contains_key(&id) {
            FileError::NotFound(name.into())
        } else if Path::new(name)
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("typ"))
        {
            FileError::InvalidUtf8
        } else {
            FileError::NotSource
        }
    }

    fn record(&self, id: FileId) {
        if self.assets.contains_key(&id) {
            self.inputs
                .lock()
                .unwrap()
                .insert(id.vpath().get_without_slash().to_owned());
        }
    }

    /// The server has already bounded and filtered the snapshot. Do not follow links or fetch packages.
    fn read(&mut self, root: &Path, dir: &Path) -> std::io::Result<()> {
        for entry in fs::read_dir(dir)? {
            let entry = entry?;
            let path = entry.path();
            let kind = entry.file_type()?;
            if entry.file_name().to_string_lossy().starts_with('.') || kind.is_symlink() {
                continue;
            }
            if kind.is_dir() {
                self.read(root, &path)?;
                continue;
            }
            if !kind.is_file() {
                continue;
            }
            let ext = path.extension().and_then(|s| s.to_str()).unwrap_or("");
            let id = file_id(path.strip_prefix(root).unwrap().to_str().unwrap());
            let data = fs::read(&path)?;
            if ext.eq_ignore_ascii_case("typ") {
                // An unrelated invalid draft must not prevent another document from opening.
                // A byte-order mark is not text; it stands on the first line, so no line number moves without it.
                if let Ok(text) = std::str::from_utf8(&data) {
                    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
                    self.sources.insert(id, Source::new(id, text.to_owned()));
                }
            }
            self.assets.insert(id, Bytes::new(data));
        }
        Ok(())
    }
}

type Line = (String, usize);
type Bounds = [f64; 4];

/// A wrapped source line can share part of a printed row with a different source line.
/// Keep the fragments separate so whitespace between them does not become a hit.
struct Fragment {
    rect: Bounds,
}

/// The share of the lower of two boxes that must overlap for them to stand on one row. A box is 1.17 em high whatever
/// the ink, so rows set closer than that overlap at their edges, while the parts of a formula in running text overlap
/// by two fifths or more. In a displayed formula, a fraction, the limits of a sum or the rows of a matrix may stand
/// further apart: such a formula has several boxes, though it is one source line.
const SAME_ROW: f64 = 0.35;

/// Add a glyph's or an image's box to the last fragment when it continues that row, else start a fragment with it.
fn group(fragments: &mut Vec<Fragment>, rect: Bounds) {
    if let Some(last) = fragments.last_mut() {
        let [left, top, right, bottom] = last.rect;
        let gap = (rect[0] - right).max(left - rect[2]);
        let overlap = bottom.min(rect[3]) - top.max(rect[1]);
        let (tall, low) = (
            (bottom - top).max(rect[3] - rect[1]),
            (bottom - top).min(rect[3] - rect[1]),
        );
        if overlap > low * SAME_ROW && gap <= tall {
            last.rect = [
                left.min(rect[0]),
                top.min(rect[1]),
                right.max(rect[2]),
                bottom.max(rect[3]),
            ];
            return;
        }
    }
    fragments.push(Fragment { rect });
}

/// Group marks by origin, never by looking for the displayed words in the source.
fn collect(
    world: &Project,
    spans: &HashMap<Span, Range<usize>>,
    frame: &Frame,
    transform: Transform,
    rows: &mut BTreeMap<Line, Vec<Fragment>>,
) {
    for (pos, item) in frame.items() {
        let at = transform.pre_concat(Transform::translate(pos.x, pos.y));
        let mut add = |span: Span, offset: usize, tl: Point, br: Point| -> Option<()> {
            let id = span.id()?;
            let source = world.sources.get(&id)?;
            let range = spans.get(&span)?;
            let index = range.start + offset;
            if index >= range.end || !source.text().is_char_boundary(index) {
                return None;
            }
            let row = source.lines().byte_to_line(index)? + 1;
            let key = (id.vpath().get_without_slash().to_owned(), row);
            let mut rect = [
                f64::INFINITY,
                f64::INFINITY,
                f64::NEG_INFINITY,
                f64::NEG_INFINITY,
            ];
            for p in [tl, br, Point::new(tl.x, br.y), Point::new(br.x, tl.y)] {
                let p = p.transform(at);
                rect[0] = rect[0].min(p.x.to_pt());
                rect[1] = rect[1].min(p.y.to_pt());
                rect[2] = rect[2].max(p.x.to_pt());
                rect[3] = rect[3].max(p.y.to_pt());
            }
            group(rows.entry(key).or_default(), rect);
            Some(())
        };
        match item {
            FrameItem::Group(g) => {
                collect(world, spans, &g.frame, at.pre_concat(g.transform), rows)
            }
            FrameItem::Image(_, size, span) => {
                add(*span, 0, Point::zero(), Point::new(size.x, size.y));
            }
            FrameItem::Text(t) => {
                let mut x = Abs::zero();
                for glyph in &t.glyphs {
                    let advance = glyph.x_advance.at(t.size);
                    let left = x + glyph.x_offset.at(t.size);
                    let base = -glyph.y_offset.at(t.size);
                    if !t.text[glyph.range()].trim().is_empty() {
                        add(
                            glyph.span.0,
                            glyph.span.1 as usize,
                            Point::new(left, base - t.size * 0.9),
                            Point::new(left + advance, base + t.size * 0.27),
                        );
                    }
                    x += advance;
                }
            }
            _ => {}
        }
    }
}

/// Traverse each source tree once. Looking up every glyph from the root repeatedly
/// would scan all preceding siblings for each character in a long chapter.
fn index_source(root: &SyntaxNode, spans: &mut HashMap<Span, Range<usize>>) {
    let mut pending = vec![(root, 0)];
    while let Some((node, start)) = pending.pop() {
        spans.insert(node.span(), start..start + node.len());
        let mut offset = start;
        for child in node.children() {
            pending.push((child, offset));
            offset += child.len();
        }
    }
}

fn map(world: &Project, doc: &PagedDocument, pdf: &[u8]) -> Value {
    let mut spans = HashMap::new();
    let inputs = world.inputs.lock().unwrap();
    for name in inputs.iter() {
        if let Some(source) = world.sources.get(&file_id(name)) {
            index_source(source.root(), &mut spans);
        }
    }
    let mut marks = Vec::new();
    for (i, page) in doc.pages().iter().enumerate() {
        let mut rows = BTreeMap::new();
        collect(world, &spans, &page.frame, Transform::identity(), &mut rows);
        let (w, h) = (page.frame.width().to_pt(), page.frame.height().to_pt());
        for ((file, line), fragments) in rows {
            for Fragment { rect: [l, t, r, b] } in fragments {
                let (x, y) = (l.max(0.), t.max(0.));
                let (width, height) = (r.min(w) - x, b.min(h) - y);
                if width > 0. && height > 0. {
                    marks.push(json!([
                        file,
                        line,
                        i + 1,
                        x / w,
                        y / h,
                        width / w,
                        height / h
                    ]));
                }
            }
        }
    }
    json!({"version":1,"pdf_sha256":format!("{:x}", Sha256::digest(pdf)),
    "pages":doc.pages().len(), "inputs":*inputs,"marks":marks})
}

/// Keep only the metadata for unused system fonts. A collection may contain several faces.
enum Face {
    Embedded(Font),
    System {
        path: PathBuf,
        index: u32,
        font: OnceLock<Option<Font>>,
    },
}

impl Face {
    fn load(&self) -> Option<Font> {
        match self {
            Self::Embedded(font) => Some(font.clone()),
            Self::System { path, index, font } => font
                .get_or_init(|| Font::new(Bytes::new(fs::read(path).ok()?), *index))
                .clone(),
        }
    }
}

fn fonts() -> (FontBook, Vec<Face>) {
    let mut book = FontBook::new();
    let mut fonts = Vec::new();
    for font in typst_assets::fonts().flat_map(|f| Font::iter(Bytes::new(f))) {
        book.push(font.info().clone());
        fonts.push(Face::Embedded(font));
    }
    if let Ok(list) = std::process::Command::new("fc-list")
        .arg("--format=%{file}\\n")
        .output()
    {
        let paths = String::from_utf8_lossy(&list.stdout);
        for path in paths.lines().collect::<BTreeSet<_>>() {
            if Path::new(path).is_absolute()
                && let Ok(data) = fs::read(path)
            {
                for font in Font::iter(Bytes::new(data)) {
                    book.push(font.info().clone());
                    fonts.push(Face::System {
                        path: path.into(),
                        index: font.index(),
                        font: OnceLock::new(),
                    });
                }
            }
        }
    }
    (book, fonts)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = env::args().skip(1).collect();
    if args.len() != 3 || args[0] != "--protocol=1" {
        return Err("usage: limn-typst --protocol=1 MAIN OUTPUT_DIR".into());
    }
    let out = Path::new(&args[2]);
    let (book, fonts) = fonts();
    let mut world = Project {
        main: file_id(&args[1]),
        now: SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() as i64,
        zone: OnceLock::new(),
        inputs: Mutex::default(),
        library: LazyHash::new(Library::default()),
        book: LazyHash::new(book),
        fonts,
        sources: HashMap::new(),
        assets: HashMap::new(),
    };
    world.read(Path::new("."), Path::new("."))?;
    let compiled = typst::compile::<PagedDocument>(&world);
    for warning in &compiled.warnings {
        let place = world.place(warning).map(|at| at + ": ").unwrap_or_default();
        eprintln!("{place}warning: {}", warning.message);
    }
    let doc = compiled.output.map_err(|errors| {
        for error in &errors {
            let place = world.place(error).unwrap_or_else(|| args[1].clone() + ":1");
            eprintln!("{place}: {}", error.message);
        }
        "Typst compilation failed"
    })?;
    let pdf = typst_pdf::pdf(&doc, &Default::default()).map_err(|e| format!("{e:?}"))?;
    fs::write(
        out.join("typst.json"),
        serde_json::to_vec(&map(&world, &doc, &pdf))?,
    )?;
    fs::write(out.join("document.pdf"), pdf)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The day changes at midnight, before 1970 too, and a zone moves it by its hours and minutes.
    #[test]
    fn a_date_is_the_day_of_the_zone() {
        let day = 24 * 60 * 60;
        assert_eq!(date_at(-1), Datetime::from_ymd(1969, 12, 31));
        assert_eq!(date_at(0), Datetime::from_ymd(1970, 1, 1));
        assert_eq!(date_at(59 * day - 1), Datetime::from_ymd(1970, 2, 28));
        assert_eq!(date_at(19_782 * day), Datetime::from_ymd(2024, 2, 29));
        assert_eq!(zone_seconds("+0900\n"), Some(9 * 60 * 60));
        assert_eq!(zone_seconds("-0330"), Some(-(3 * 60 + 30) * 60));
        for unknown in ["", "UTC", "+", "+9", "+%z"] {
            assert_eq!(zone_seconds(unknown), None, "{unknown}");
        }
    }

    #[test]
    fn combine_adjacent_glyphs_but_separate_columns_and_rows() {
        let mut fragments = Vec::new();
        for rect in [
            [0., 0., 1., 1.],
            [1., 0., 2., 1.],
            [5., 0., 6., 1.],
            [5., 1., 6., 2.],
        ] {
            group(&mut fragments, rect);
        }
        assert_eq!(fragments.len(), 3);
        assert_eq!(fragments[0].rect, [0., 0., 2., 1.]);
    }

    /// At `leading: 0.5em`, which the IEEE template sets, the glyph boxes of consecutive rows overlap by a few
    /// hundredths of an em. A source line wrapped over two rows is still two fragments: one box over both would cover
    /// the words of the next source line, which starts on the second row.
    #[test]
    fn rows_set_tightly_stay_separate_fragments() {
        let mut fragments = Vec::new();
        for rect in [
            [0., 0., 100., 11.7],
            [0., 11.6, 10., 23.3],
            [10., 11.6, 20., 23.3],
        ] {
            group(&mut fragments, rect);
        }
        let rects: Vec<_> = fragments.iter().map(|f| f.rect).collect();
        assert_eq!(rects, [[0., 0., 100., 11.7], [0., 11.6, 20., 23.3]]);
    }

    /// In running text, a superscript and the parts of a fraction are raised or lowered against the text beside them and
    /// belong to its row: such a formula is one box.
    #[test]
    fn a_formula_in_running_text_stays_one_fragment() {
        let mut fragments = Vec::new();
        for rect in [
            [0., 0., 5., 11.7],
            [5., -1., 9., 7.2],
            [10., -6.8, 15., 4.9],
            [10., 6.8, 15., 18.5],
            [16., 0., 20., 11.7],
        ] {
            group(&mut fragments, rect);
        }
        assert_eq!(fragments.len(), 1);
    }
}
