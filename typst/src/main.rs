//! Produce a PDF and line geometry from the same offline Typst compilation.
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeSet, HashMap},
    env, fs,
    ops::Range,
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
    time::{Instant, SystemTime, UNIX_EPOCH},
};
use typst::{
    Library, LibraryExt, World, WorldExt,
    diag::{FileError, FileResult, SourceDiagnostic},
    foundations::{Bytes, Datetime, Duration},
    syntax::{FileId, RootedPath, Source, VirtualPath, VirtualRoot},
    text::{Font, FontBook},
    utils::LazyHash,
};
use typst_layout::PagedDocument;

mod origins;
use origins::{Bounds, Origin};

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

/// The project with some of its sources in another wording.
struct Reworded<'a> {
    project: &'a Project,
    sources: HashMap<FileId, Source>,
    assets: HashMap<FileId, Bytes>,
}

impl World for Reworded<'_> {
    fn library(&self) -> &LazyHash<Library> {
        self.project.library()
    }
    fn book(&self) -> &LazyHash<FontBook> {
        self.project.book()
    }
    fn font(&self, i: usize) -> Option<Font> {
        self.project.font(i)
    }
    fn main(&self) -> FileId {
        self.project.main
    }
    fn today(&self, offset: Option<Duration>) -> Option<Datetime> {
        self.project.today(offset)
    }
    fn source(&self, id: FileId) -> FileResult<Source> {
        let known = self
            .sources
            .get(&id)
            .or_else(|| self.project.sources.get(&id));
        known.cloned().ok_or_else(|| self.project.unread(id))
    }
    fn file(&self, id: FileId) -> FileResult<Bytes> {
        let known = self
            .assets
            .get(&id)
            .or_else(|| self.project.assets.get(&id));
        known.cloned().ok_or_else(|| self.project.unread(id))
    }
}

impl Project {
    /// The document as it is laid out with some files in another wording, or the places where the compiler finds fault.
    fn again(
        &self,
        texts: HashMap<FileId, String>,
    ) -> Result<PagedDocument, Vec<(FileId, Range<usize>)>> {
        let mut world = Reworded {
            project: self,
            sources: HashMap::new(),
            assets: HashMap::new(),
        };
        for (id, text) in texts {
            world.assets.insert(id, Bytes::from_string(text.clone()));
            if self.sources.contains_key(&id) {
                world.sources.insert(id, Source::new(id, text));
            }
        }
        unharmed(|| typst::compile::<PagedDocument>(&world).output)
            .ok_or_else(Vec::new)?
            .map_err(|errors| {
                errors
                    .iter()
                    .filter_map(|error| Some((error.span.id()?, world.range(error.span)?)))
                    .collect()
            })
    }

    /// The sources that the build read.
    fn read_sources(&self) -> Vec<&Source> {
        let inputs = self.inputs.lock().unwrap();
        inputs
            .iter()
            .filter_map(|name| self.sources.get(&file_id(name)))
            .collect()
    }

    /// The text of a file, if it is one.
    fn text_of(&self, id: FileId) -> Option<&str> {
        match self.sources.get(&id) {
            Some(source) => Some(source.text()),
            None => std::str::from_utf8(self.assets.get(&id)?).ok(),
        }
    }

    /// The files of some endings that the build read, as long as they are no longer than `most` bytes.
    fn read_data(&self, endings: &[&str], most: usize) -> Vec<FileId> {
        let inputs = self.inputs.lock().unwrap();
        let wanted = |name: &&String| {
            let ending = Path::new(name.as_str())
                .extension()
                .and_then(|ending| ending.to_str());
            ending.is_some_and(|ending| endings.contains(&ending.to_ascii_lowercase().as_str()))
        };
        let ids = inputs.iter().filter(wanted).map(|name| file_id(name));
        ids.filter(|id| self.assets.get(id).is_some_and(|data| data.len() <= most))
            .collect()
    }

    /// The names of the files that hold the same bytes as the one whose bytes stand at an address.
    fn image_paths(&self, at: usize) -> Vec<String> {
        let Some(image) = self
            .assets
            .values()
            .find(|data| data.as_ptr() as usize == at)
        else {
            return vec![];
        };
        let same = self
            .assets
            .iter()
            .filter(|(_, data)| data.len() == image.len() && *data == image);
        same.map(|(id, _)| id.vpath().get_without_slash().to_owned())
            .collect()
    }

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

    /// The line that tells an error: its place and its words. One without a place says "error" there, and no line of
    /// the main file, where a reader would look for a fault that is not in it.
    fn told(&self, error: &SourceDiagnostic) -> String {
        let place = self.place(error).unwrap_or_else(|| "error".into());
        format!("{place}: {}", error.message)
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

/// The share of the lower of two boxes that must overlap for them to stand on one row. A box is 1.17 em high whatever
/// the ink, so rows set closer than that overlap at their edges, while the parts of a formula in running text overlap
/// by two fifths or more. In a displayed formula, a fraction, the limits of a sum or the rows of a matrix may stand
/// further apart: such a formula has several boxes, though it is one source line.
const SAME_ROW: f64 = 0.35;

/// What `work` gives, None when it panics. The pages are made by then: a flaw of the compiler that only another wording
/// of the manuscript meets must not cost them.
fn unharmed<T>(work: impl FnOnce() -> T) -> Option<T> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(work)).ok()
}

/// How many of the boxes made since are looked at before a line's text goes on in its last box.
const BETWEEN: usize = 64;

/// The box of a line's text with the next glyph or image of that line, None when the glyph stands on another row or apart.
fn joined(last: Bounds, rect: Bounds) -> Option<Bounds> {
    let [left, top, right, bottom] = last;
    let gap = (rect[0] - right).max(left - rect[2]);
    let overlap = bottom.min(rect[3]) - top.max(rect[1]);
    let (tall, low) = (
        (bottom - top).max(rect[3] - rect[1]),
        (bottom - top).min(rect[3] - rect[1]),
    );
    (overlap > low * SAME_ROW && gap <= tall).then(|| {
        [
            left.min(rect[0]),
            top.min(rect[1]),
            right.max(rect[2]),
            bottom.max(rect[3]),
        ]
    })
}

/// Whether the middle of a box lies in another.
fn stands_in(inner: Bounds, outer: Bounds) -> bool {
    let (x, y) = ((inner[0] + inner[2]) / 2., (inner[1] + inner[3]) / 2.);
    outer[0] < x && x < outer[2] && outer[1] < y && y < outer[3]
}

/// Group the glyphs of each page by the line they come from. A box holds the text of one line alone: a line's text goes on
/// in the same box only while no other line's stands between, so that a drag over a word that a function printed into a
/// sentence touches no other. The rows of `marks` are [file, line, page, x, y, width, height]. `origins` says of each how
/// the line was found, how many letters the box holds, and a second line that has to do with it, if any.
fn map(world: &Project, doc: &PagedDocument, pdf: &[u8], took: std::time::Duration) -> Value {
    let glyphs = origins::printed(doc);
    let known = origins::origins(world, &glyphs, took);
    let inputs = world.inputs.lock().unwrap().clone();
    struct Mark {
        origin: Origin,
        page: usize,
        rect: Bounds,
        letters: usize,
    }
    let mut marks: Vec<Mark> = Vec::new();
    // The last box of each line on the page, and where the page's boxes begin.
    let mut last: HashMap<Origin, usize> = HashMap::new();
    let mut first = 0;
    for (glyph, origin) in glyphs.iter().zip(known) {
        let Some(origin) = origin else { continue };
        if marks.last().is_some_and(|mark| mark.page != glyph.page) {
            last.clear();
            first = marks.len();
        }
        let letters = origins::weight(glyph);
        if let Some(&at) = last.get(&origin)
            && let Some(rect) = joined(marks[at].rect, glyph.rect)
            && !marks[(at + 1).max(first)..]
                .iter()
                .rev()
                .take(BETWEEN)
                .any(|other| stands_in(other.rect, rect))
        {
            marks[at].rect = rect;
            marks[at].letters += letters;
            continue;
        }
        last.insert(origin, marks.len());
        marks.push(Mark {
            origin,
            page: glyph.page,
            rect: glyph.rect,
            letters,
        });
    }
    let name = |id: FileId| id.vpath().get_without_slash().to_owned();
    let (mut rows, mut about) = (Vec::new(), Vec::new());
    for Mark {
        origin,
        page,
        rect: [l, t, r, b],
        letters,
    } in marks
    {
        let frame = &doc.pages()[page].frame;
        let (w, h) = (frame.width().to_pt(), frame.height().to_pt());
        let (x, y) = (l.max(0.), t.max(0.));
        let (width, height) = (r.min(w) - x, b.min(h) - y);
        if width > 0. && height > 0. {
            rows.push(json!([
                name(origin.file),
                origin.line,
                page + 1,
                x / w,
                y / h,
                width / w,
                height / h
            ]));
            about.push(json!([
                origin.how.name(),
                letters,
                origin.other.map(|(id, line)| json!([name(id), line]))
            ]));
        }
    }
    json!({"version":1,"pdf_sha256":format!("{:x}", Sha256::digest(pdf)),
    "pages":doc.pages().len(), "inputs":inputs,"marks":rows,"origins":about})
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
    let start = Instant::now();
    let compiled = typst::compile::<PagedDocument>(&world);
    let took = start.elapsed();
    for warning in &compiled.warnings {
        let place = world.place(warning).map(|at| at + ": ").unwrap_or_default();
        eprintln!("{place}warning: {}", warning.message);
    }
    let failed = |errors: &[SourceDiagnostic]| {
        for error in errors {
            eprintln!("{}", world.told(error));
        }
        "Typst compilation failed"
    };
    let doc = compiled.output.map_err(|errors| failed(&errors))?;
    let pdf = typst_pdf::pdf(&doc, &Default::default()).map_err(|errors| failed(&errors))?;
    fs::write(
        out.join("typst.json"),
        serde_json::to_vec(&map(&world, &doc, &pdf, took))?,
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

    /// The boxes of one line's glyphs, each joined to the last box when it can be.
    fn boxes(glyphs: &[Bounds]) -> Vec<Bounds> {
        let mut out: Vec<Bounds> = Vec::new();
        for &rect in glyphs {
            match out
                .last_mut()
                .and_then(|last| Some((joined(*last, rect)?, last)))
            {
                Some((both, last)) => *last = both,
                None => out.push(rect),
            }
        }
        out
    }

    /// A layout that panics is one that tells nothing, and the build goes on.
    #[test]
    fn a_panic_of_the_compiler_ends_the_trial_alone() {
        assert_eq!(unharmed(|| 3), Some(3));
        assert_eq!(unharmed(|| -> u8 { panic!("a flaw") }), None);
    }

    /// An error names its file and line; one that Typst gives no place names none.
    #[test]
    fn an_error_without_a_place_names_no_line() {
        let world = project(&[("main.typ", "One.\n\n#wrong\n")]);
        let errors = typst::compile::<PagedDocument>(&world).output.unwrap_err();
        assert_eq!(
            world.told(&errors[0]),
            "main.typ:3: unknown variable: wrong"
        );
        let nowhere = SourceDiagnostic::error(typst::syntax::Span::detached(), "too deep");
        assert_eq!(world.told(&nowhere), "error: too deep");
    }

    /// Glyphs beside each other are one box; one across a gutter or on the next row begins another.
    #[test]
    fn combine_adjacent_glyphs_but_separate_columns_and_rows() {
        let found = boxes(&[
            [0., 0., 1., 1.],
            [1., 0., 2., 1.],
            [5., 0., 6., 1.],
            [5., 1., 6., 2.],
        ]);
        assert_eq!(found.len(), 3);
        assert_eq!(found[0], [0., 0., 2., 1.]);
    }

    /// At `leading: 0.5em`, which the IEEE template sets, the glyph boxes of consecutive rows overlap by a few
    /// hundredths of an em. A source line wrapped over two rows is still two fragments: one box over both would cover
    /// the words of the next source line, which starts on the second row.
    #[test]
    fn rows_set_tightly_stay_separate_fragments() {
        let found = boxes(&[
            [0., 0., 100., 11.7],
            [0., 11.6, 10., 23.3],
            [10., 11.6, 20., 23.3],
        ]);
        assert_eq!(found, [[0., 0., 100., 11.7], [0., 11.6, 20., 23.3]]);
    }

    /// In running text, a superscript and the parts of a fraction are raised or lowered against the text beside them and
    /// belong to its row: such a formula is one box.
    #[test]
    fn a_formula_in_running_text_stays_one_fragment() {
        let found = boxes(&[
            [0., 0., 5., 11.7],
            [5., -1., 9., 7.2],
            [10., -6.8, 15., 4.9],
            [10., 6.8, 15., 18.5],
            [16., 0., 20., 11.7],
        ]);
        assert_eq!(found.len(), 1);
    }

    /// A project of files held in memory, with the fonts of the compiler alone.
    pub(crate) fn project(files: &[(&str, &str)]) -> Project {
        let (mut book, mut fonts) = (FontBook::new(), Vec::new());
        for font in typst_assets::fonts().flat_map(|f| Font::iter(Bytes::new(f))) {
            book.push(font.info().clone());
            fonts.push(Face::Embedded(font));
        }
        let mut world = Project {
            main: file_id("main.typ"),
            now: 0,
            zone: OnceLock::from(0),
            inputs: Mutex::default(),
            library: LazyHash::new(Library::default()),
            book: LazyHash::new(book),
            fonts,
            sources: HashMap::new(),
            assets: HashMap::new(),
        };
        for (name, text) in files {
            let id = file_id(name);
            if name.ends_with(".typ") {
                world.sources.insert(id, Source::new(id, text.to_string()));
            }
            world
                .assets
                .insert(id, Bytes::from_string(text.to_string()));
        }
        world
    }

    /// The rows of a project's map, each with what `origins` says of it.
    fn rows(files: &[(&str, &str)]) -> Vec<(Value, Value)> {
        let world = project(files);
        let doc = typst::compile::<PagedDocument>(&world).output.unwrap();
        let said = map(&world, &doc, b"", std::time::Duration::ZERO);
        let of = |key: &str| said[key].as_array().unwrap().clone();
        assert_eq!(of("marks").len(), of("origins").len());
        of("marks").into_iter().zip(of("origins")).collect()
    }

    /// A row keeps the seven values the first readers know, and names Typst sources alone: such a reader refuses a map
    /// with any other. What was added stands beside the rows.
    #[test]
    fn an_earlier_reader_still_knows_the_rows() {
        let found = rows(&[
            (
                "main.typ",
                "Written here.\n#table(..csv(\"a.csv\").flatten())",
            ),
            ("a.csv", "pump,valve\n"),
        ]);
        assert!(!found.is_empty());
        for (row, _) in &found {
            let row = row.as_array().unwrap();
            assert_eq!(row.len(), 7);
            assert_eq!(row[0], "main.typ");
        }
    }

    /// A box never covers a word that another line printed between two words of this one.
    #[test]
    fn a_word_that_a_name_prints_is_its_own_box() {
        let found = rows(&[(
            "main.typ",
            "#let plant(x) = [#x]\nThe pump of #plant(\"Riverside\") runs at night.",
        )]);
        let lines: Vec<_> = found
            .iter()
            .map(|(_, about)| about[1].as_u64().unwrap())
            .collect();
        assert_eq!(lines, [9, 9, 11]);
        let edge = |i: usize| {
            (
                found[i].0[3].as_f64().unwrap(),
                found[i].0[3].as_f64().unwrap() + found[i].0[5].as_f64().unwrap(),
            )
        };
        assert!(edge(0).1 <= edge(1).0 + 1e-6 && edge(1).1 <= edge(2).0 + 1e-6);
    }
}
