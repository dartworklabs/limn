//! Which line of the manuscript wrote each printed letter.
//!
//! A glyph's span names the syntax node it was printed by. For text written in markup that node is the text itself. For
//! text that an expression printed (`#title`) it is the expression, and the letters stand elsewhere: in the string or
//! the text that was handed to it. Those are found by trial, not by likeness. Every string and text that holds the
//! printed letters gets other letters of its own, the document is laid out once more, and letters that changed into
//! those of one string were written by it.
use crate::Project;
use std::{
    collections::{HashMap, HashSet},
    ops::Range,
    time::{Duration, Instant},
};
use typst::{
    WorldExt,
    layout::{Abs, Frame, FrameItem, Point, Transform},
    syntax::{FileId, LinkedNode, Source, Span, SyntaxKind, SyntaxNode},
    visualize::ImageKind,
};
use typst_layout::PagedDocument;

pub type Bounds = [f64; 4];

/// A letter or a cluster of them as it is printed, or an image: where, and the node and the offset in it that it names.
pub struct Glyph {
    pub page: usize,
    pub rect: Bounds,
    item: usize,
    span: Span,
    offset: usize,
    text: Shown,
}

/// What a glyph prints. An image has the bytes it was read from.
enum Shown {
    Letters(Vec<char>),
    Image(Option<usize>),
}

/// How the line was found that a glyph is said to come from.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum How {
    /// The line writes the letters.
    Written,
    /// The line writes the letters in a string or a text that another line prints.
    Handed,
    /// The line's expression prints letters that no line was seen to write: a counter, a reference, a data file.
    Called,
    /// The compiler names no place, as for a list's marker: the line of the text beside it.
    Beside,
}

impl How {
    /// The word the map writes for it.
    pub fn name(self) -> &'static str {
        match self {
            Self::Written => "written",
            Self::Handed => "handed",
            Self::Called => "called",
            Self::Beside => "beside",
        }
    }
}

/// The line, from 1, that a glyph comes from, and a second line that has to do with it: the one that prints what the
/// first one writes, or the reverse.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct Origin {
    pub file: FileId,
    pub line: usize,
    pub how: How,
    pub other: Option<(FileId, usize)>,
}

/// The letters of a glyph, a string or a text that are compared: no blanks, no case, and no hyphens, as the end of a row
/// may have one that nobody wrote.
fn letters(text: &str) -> impl Iterator<Item = char> + '_ {
    text.chars()
        .filter(|c| {
            !c.is_whitespace()
                && !c.is_control()
                && !matches!(c, '-' | '\u{ad}' | '\u{2010}' | '\u{2011}')
        })
        .map(|c| c.to_lowercase().next().unwrap_or(c))
}

/// Every glyph and image of a laid-out document, in the order the layout holds them.
pub fn printed(doc: &PagedDocument) -> Vec<Glyph> {
    let mut out = Vec::new();
    let mut item = 0;
    for (page, laid) in doc.pages().iter().enumerate() {
        walk(
            &laid.frame,
            Transform::identity(),
            page,
            &mut item,
            &mut out,
        );
    }
    out
}

fn walk(frame: &Frame, at: Transform, page: usize, item: &mut usize, out: &mut Vec<Glyph>) {
    for (pos, inner) in frame.items() {
        let at = at.pre_concat(Transform::translate(pos.x, pos.y));
        let bounds = |tl: Point, br: Point| {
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
            rect
        };
        *item += 1;
        match inner {
            FrameItem::Group(g) => walk(&g.frame, at.pre_concat(g.transform), page, item, out),
            FrameItem::Image(image, size, span) => {
                let data = match image.kind() {
                    ImageKind::Raster(raster) => Some(raster.data().as_ptr() as usize),
                    ImageKind::Svg(svg) => Some(svg.data().as_ptr() as usize),
                    ImageKind::Pdf(_) => None,
                };
                out.push(Glyph {
                    page,
                    rect: bounds(Point::zero(), Point::new(size.x, size.y)),
                    item: *item,
                    span: *span,
                    offset: 0,
                    text: Shown::Image(data),
                });
            }
            FrameItem::Text(t) => {
                let mut x = Abs::zero();
                for glyph in &t.glyphs {
                    let advance = glyph.x_advance.at(t.size);
                    let left = x + glyph.x_offset.at(t.size);
                    let base = -glyph.y_offset.at(t.size);
                    let own = &t.text[glyph.range()];
                    if !own.trim().is_empty() {
                        out.push(Glyph {
                            page,
                            rect: bounds(
                                Point::new(left, base - t.size * 0.9),
                                Point::new(left + advance, base + t.size * 0.27),
                            ),
                            item: *item,
                            span: glyph.span.0,
                            offset: glyph.span.1 as usize,
                            text: Shown::Letters(letters(own).collect()),
                        });
                    }
                    x += advance;
                }
            }
            _ => {}
        }
    }
}

/// The nodes of the sources a build read, by their spans. Looking up every glyph from the root would scan all preceding
/// siblings for each character of a long chapter.
struct Nodes(HashMap<Span, Node>);

/// Where a node stands, what it is, and where the content begins that it stands in.
struct Node {
    range: Range<usize>,
    kind: SyntaxKind,
    within: usize,
}

impl Nodes {
    fn of(sources: &[&Source]) -> Self {
        let mut spans = HashMap::new();
        for source in sources {
            let mut pending: Vec<(&SyntaxNode, usize, usize)> = vec![(source.root(), 0, 0)];
            while let Some((node, start, within)) = pending.pop() {
                spans.insert(
                    node.span(),
                    Node {
                        range: start..start + node.len(),
                        kind: node.kind(),
                        within,
                    },
                );
                let within = if node.kind() == SyntaxKind::Markup {
                    start
                } else {
                    within
                };
                let mut offset = start;
                for child in node.children() {
                    pending.push((child, offset, within));
                    offset += child.len();
                }
            }
        }
        Self(spans)
    }
}

/// A string or a text of the sources, or a value of a data file: the letters it writes and the byte each stands at.
struct Literal {
    file: FileId,
    /// Whether a source compares it, looks something up by it or hands it to a setting that is no text.
    key: bool,
    range: Range<usize>,
    letters: Vec<char>,
    at: Vec<usize>,
    /// Whether a word begins at the letter, and one after the last.
    starts: Vec<bool>,
}

/// A letter that is part of a word or a number.
fn wordy(c: char) -> bool {
    c.is_alphanumeric()
}

/// Whether a string only says how to number: "1.1", "(a)", "I".
fn numbers(text: &str) -> bool {
    let signs: Vec<char> = text.chars().collect();
    signs.iter().any(|c| wordy(*c))
        && signs
            .iter()
            .all(|c| !wordy(*c) || "1aAiIαΑ一가ㄱ*".contains(*c))
        && signs
            .windows(2)
            .all(|pair| !wordy(pair[0]) || !wordy(pair[1]))
}

/// The settings and functions whose strings are names, not text.
const NO_TEXT: [&str; 30] = [
    "font",
    "lang",
    "region",
    "script",
    "weight",
    "style",
    "paper",
    "fill",
    "stroke",
    "format",
    "theme",
    "color",
    "image",
    "rgb",
    "read",
    "csv",
    "json",
    "yaml",
    "toml",
    "xml",
    "cbor",
    "plugin",
    "bibliography",
    "regex",
    "label",
    "state",
    "counter",
    "symbol",
    "selector",
    "display",
];

/// The methods that print the string they are given, or keep it: any other looks something up by it.
const KEEPS: [&str; 6] = ["join", "push", "insert", "with", "update", "step"];

/// Whether a string is a key where it stands: compared, looked up by, or the name of a font, a colour or a file.
fn is_key(node: &LinkedNode, source: &Source) -> bool {
    let word = |n: &LinkedNode| source.text()[n.range()].to_owned();
    let Some(above) = node.parent() else {
        return false;
    };
    let first = above
        .children()
        .next()
        .is_some_and(|c| c.offset() == node.offset());
    match above.kind() {
        SyntaxKind::Keyed => first,
        SyntaxKind::Binary => above.children().any(|c| {
            matches!(
                c.kind(),
                SyntaxKind::EqEq | SyntaxKind::ExclEq | SyntaxKind::In | SyntaxKind::Not
            )
        }),
        SyntaxKind::Named => above
            .children()
            .next()
            .is_some_and(|name| NO_TEXT.contains(&word(&name).as_str())),
        SyntaxKind::Args => {
            let Some(called) = above.parent().and_then(|call| call.children().next()) else {
                return false;
            };
            let name = called
                .children()
                .last()
                .filter(|_| called.kind() == SyntaxKind::FieldAccess);
            match name {
                Some(name) => {
                    !KEEPS.contains(&word(&name).as_str())
                        && called
                            .children()
                            .next()
                            .is_some_and(|of| word(&of) != "std")
                }
                None => NO_TEXT.contains(&word(&called).as_str()),
            }
        }
        SyntaxKind::Array => {
            above
                .parent()
                .is_some_and(|n| n.kind() == SyntaxKind::Named)
                && is_key(above, source)
        }
        _ => false,
    }
}

/// The kinds of file whose values a document can print, and the most bytes of one that are looked at.
const DATA: [&str; 8] = ["csv", "tsv", "json", "yaml", "yml", "toml", "bib", "txt"];
const DATA_LIMIT: usize = 1 << 20;

/// The values of a data file: what stands between its separators, without the names of its fields.
fn values(file: FileId, text: &str, out: &mut Vec<Literal>) {
    let ends = |c: char| ",;\t\n\r\"{}[]\\:=|*_'`#$".contains(c);
    let bytes = text.as_bytes();
    let (mut from, mut entry) = (0, false);
    while from < text.len() {
        let to = text[from..].find(ends).map_or(text.len(), |n| from + n);
        let head = text[..from].rfind('\n').map_or(0, |n| n + 1);
        let after = text[to..].trim_start_matches(|c: char| {
            c == '_' || text[to..].starts_with('_') && c.is_alphanumeric()
        });
        let after = after.trim_start_matches('"').trim_start_matches(' ');
        let named =
            after.starts_with('=') || after.starts_with(':') && !after[1..].starts_with("//");
        // The key of a bibliography's entry stands between its brace and its first comma.
        entry = entry || text[head..].starts_with('@') && !text[head..from].contains(',');
        if !(named || entry) {
            let mut one = Literal {
                file,
                key: false,
                range: from..to,
                letters: vec![],
                at: vec![],
                starts: vec![],
            };
            let mut inside = false;
            for (i, c) in text[from..to].char_indices() {
                if let Some(low) = letters(c.encode_utf8(&mut [0; 4])).next() {
                    one.letters.push(low);
                    one.at.push(from + i);
                    one.starts.push(!inside || !wordy(c));
                }
                inside = wordy(c);
            }
            if one.letters.iter().any(|c| wordy(*c)) {
                out.push(one);
            }
        }
        entry = false;
        // A backslash takes the sign after it along.
        let mut next = to + text[to..].chars().next().map_or(1, char::len_utf8);
        if bytes.get(to) == Some(&b'\\') {
            next += match bytes.get(next) {
                Some(b'u') => 5,
                _ => text[next..].chars().next().map_or(0, char::len_utf8),
            };
        }
        from = (next..=text.len())
            .find(|&at| text.is_char_boundary(at))
            .unwrap_or(text.len());
    }
}

/// The names the sources compare with or look up by, and the names of their dictionaries' fields.
fn keys(source: &Source, out: &mut HashSet<String>) {
    let mut pending = vec![LinkedNode::new(source.root())];
    while let Some(node) = pending.pop() {
        if node.kind() == SyntaxKind::Str && is_key(&node, source) {
            out.insert(source.text()[node.range()].trim_matches('"').to_owned());
        }
        if node.kind() == SyntaxKind::Named && node.parent_kind() == Some(SyntaxKind::Dict) {
            out.extend(
                node.children()
                    .next()
                    .map(|name| source.text()[name.range()].to_owned()),
            );
        }
        pending.extend(node.children());
    }
}

/// The strings and texts of a source that can print, in its order. `keys` are the names that some source looks up by.
fn literals(source: &Source, keys: &HashSet<String>, out: &mut Vec<Literal>) {
    fn visit(node: &LinkedNode, source: &Source, keys: &HashSet<String>, out: &mut Vec<Literal>) {
        match node.kind() {
            SyntaxKind::ModuleImport | SyntaxKind::ModuleInclude => return,
            SyntaxKind::Str | SyntaxKind::Text => {
                let range = node.range();
                let text = &source.text()[range.clone()];
                let is_text = node.kind() == SyntaxKind::Text;
                if !text.contains("\\u") && (is_text || !numbers(text.trim_matches('"'))) {
                    let key =
                        !is_text && (keys.contains(text.trim_matches('"')) || is_key(node, source));
                    let mut one = Literal {
                        file: source.id(),
                        key,
                        range: range.clone(),
                        letters: vec![],
                        at: vec![],
                        starts: vec![],
                    };
                    let (mut escaped, mut inside) = (false, false);
                    let end = if is_text {
                        text.len()
                    } else {
                        text.len().saturating_sub(1)
                    };
                    for (i, c) in text.char_indices() {
                        if !is_text && (i == 0 || i >= end) {
                            continue;
                        }
                        if !is_text && !escaped && c == '\\' {
                            escaped = true;
                            continue;
                        }
                        let kept = !(std::mem::take(&mut escaped) && matches!(c, 'n' | 'r' | 't'));
                        if kept && let Some(low) = letters(c.encode_utf8(&mut [0; 4])).next() {
                            one.letters.push(low);
                            one.at.push(range.start + i);
                            one.starts.push(!inside || !wordy(c));
                        }
                        inside = kept && wordy(c);
                    }
                    if one.letters.iter().any(|c| wordy(*c)) {
                        out.push(one);
                    }
                }
            }
            _ => {}
        }
        for child in node.children() {
            visit(&child, source, keys, out);
        }
    }
    visit(&LinkedNode::new(source.root()), source, keys, out);
}

/// Another letter of the same kind for letter number `i` of the `k`-th literal that holds the same letters. Two of those
/// differ at the first letter while there are fewer than the kind has letters. `blend` is of the literal's letters: it
/// keeps a word from changing alike in two literals that both hold it.
fn other_letter(c: char, i: usize, k: usize, blend: u64) -> char {
    let turn = |first: u32, count: u32| {
        let mixed = (blend ^ (i as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15))
            .wrapping_mul(0xD6E8_FEB8_6659_FD93)
            >> 40;
        let step = 1 + ((k as u64 * (i as u64 % 5 * 2 + 1) + mixed) % u64::from(count - 1)) as u32;
        char::from_u32(first + (c as u32 - first + step) % count).unwrap_or(c)
    };
    match c {
        '0'..='9' => turn(48, 10),
        'a'..='z' => turn(97, 26),
        'A'..='Z' => turn(65, 26),
        '가'..='힣' => turn(0xAC00, 11172),
        '一'..='龥' => turn(0x4E00, 20000),
        'а'..='я' => turn(0x430, 32),
        'А'..='Я' => turn(0x410, 32),
        'α'..='ρ' => turn(0x3B1, 17),
        'ぁ'..='ん' => turn(0x3041, 83),
        'ァ'..='ン' => turn(0x30A1, 83),
        'ا'..='غ' => turn(0x627, 20),
        _ => c,
    }
}

/// One printing of a value: the glyphs, in the order of the value's letters, and those letters.
struct Printing {
    glyphs: Vec<usize>,
    letters: Vec<char>,
    /// Whether a word begins at the letter.
    starts: Vec<bool>,
}

/// A letter of a script that runs from right to left.
fn runs_left(c: char) -> bool {
    matches!(c, '\u{590}'..='\u{8FF}' | '\u{FB1D}'..='\u{FDFF}' | '\u{FE70}'..='\u{FEFF}')
}

/// The printings of each expression, in the order of the layout. The offset of a glyph counts from the start of the
/// value, so a new printing begins where it falls back.
fn printings(glyphs: &[Glyph], of: impl Fn(&Glyph) -> bool) -> HashMap<Span, Vec<Printing>> {
    let own = |i: usize| match &glyphs[i].text {
        Shown::Letters(own) => &own[..],
        Shown::Image(_) => &[],
    };
    let mut out: HashMap<Span, Vec<(Option<usize>, Vec<usize>)>> = HashMap::new();
    let mut from = 0;
    while from < glyphs.len() {
        let first = &glyphs[from];
        let mut to = from + 1;
        while to < glyphs.len() && glyphs[to].item == first.item && glyphs[to].span == first.span {
            to += 1;
        }
        if of(first) {
            let mut run: Vec<usize> = (from..to).collect();
            if run.iter().any(|&i| own(i).iter().any(|c| runs_left(*c))) {
                // It stands in the order of the page.
                run.sort_by_key(|i| glyphs[*i].offset);
            }
            let known = out.entry(first.span).or_default();
            for i in run {
                // The hyphen at the end of a row has the offset of the letter after it.
                let at = (!own(i).is_empty()).then_some(glyphs[i].offset);
                match known.last_mut() {
                    Some((end, held)) if at.is_none() || end.is_none() || at > *end => {
                        *end = at.or(*end);
                        held.push(i);
                    }
                    _ => known.push((at, vec![i])),
                }
            }
        }
        from = to;
    }
    let whole = |held: Vec<usize>| {
        let (mut text, mut starts): (Vec<char>, Vec<bool>) = Default::default();
        let mut end = usize::MAX;
        for i in &held {
            let Shown::Letters(own) = &glyphs[*i].text else {
                continue;
            };
            for (k, c) in own.iter().enumerate() {
                let gap = k == 0 && glyphs[*i].offset != end;
                let joined = !gap && text.last().is_some_and(|last| wordy(*last)) && wordy(*c);
                text.push(*c);
                starts.push(!joined);
            }
            end = glyphs[*i].offset + own.iter().map(|c| c.len_utf8()).sum::<usize>();
        }
        Printing {
            glyphs: held,
            letters: text,
            starts,
        }
    };
    out.into_iter()
        .map(|(span, held)| (span, held.into_iter().map(|(_, run)| whole(run)).collect()))
        .collect()
}

/// The literals by their first letters, and by their words with the letter each begins at.
struct Index<'a> {
    all: &'a [Literal],
    first: HashMap<(char, Option<char>), Vec<usize>>,
    words: HashMap<&'a [char], Vec<(usize, usize)>>,
}

/// Where a literal and a printing hold the same letters.
#[derive(Clone, Copy)]
struct Match {
    literal: usize,
    in_print: usize,
    in_literal: usize,
    len: usize,
}

/// The words of a text, as ranges of its letters.
fn words(text: &[char], starts: &[bool]) -> Vec<Range<usize>> {
    let mut out: Vec<Range<usize>> = Vec::new();
    for (i, c) in text.iter().enumerate() {
        match out.last_mut() {
            Some(last) if wordy(*c) && last.end == i && !starts[i] => last.end += 1,
            _ if wordy(*c) => out.push(i..i + 1),
            _ => {}
        }
    }
    out
}

/// The most literals looked at for one printing: a word that hundreds of strings hold is told by none of them.
const MOST: usize = 256;

impl<'a> Index<'a> {
    fn of(all: &'a [Literal]) -> Self {
        let mut index = Self {
            all,
            first: HashMap::new(),
            words: HashMap::new(),
        };
        for (i, one) in all.iter().enumerate() {
            index
                .first
                .entry((one.letters[0], one.letters.get(1).copied()))
                .or_default()
                .push(i);
            for word in words(&one.letters, &one.starts) {
                index
                    .words
                    .entry(&one.letters[word.clone()])
                    .or_default()
                    .push((i, word.start));
            }
        }
        index
    }

    /// Every way a literal may have written part of a printing: the literal whole, the printing out of a longer one, or
    /// one word of it, as in the authors of a book.
    fn matches(&self, print: &Printing) -> Vec<Match> {
        let text = &print.letters;
        let mut out = Vec::new();
        let edge = |at: usize| {
            at == 0
                || at >= text.len()
                || print.starts[at]
                || !wordy(text[at])
                || !wordy(text[at - 1])
                || !text[at].is_ascii()
        };
        for at in 0..text.len() {
            if !edge(at) {
                continue;
            }
            for key in [(text[at], text.get(at + 1).copied()), (text[at], None)] {
                for &i in self.first.get(&key).into_iter().flatten().take(MOST) {
                    let own = &self.all[i].letters;
                    if text[at..].starts_with(own) && edge(at + own.len()) {
                        out.push(Match {
                            literal: i,
                            in_print: at,
                            in_literal: 0,
                            len: own.len(),
                        });
                    }
                }
                if key.1.is_none() {
                    break;
                }
            }
        }
        let mut rare: Option<&Vec<(usize, usize)>> = None;
        for word in words(text, &print.starts) {
            let Some(held) = self.words.get(&text[word.clone()]) else {
                continue;
            };
            if word.len() > 1 {
                out.extend(held.iter().take(MOST).map(|&(literal, in_literal)| Match {
                    literal,
                    in_print: word.start,
                    in_literal,
                    len: word.len(),
                }));
            }
            rare = rare
                .filter(|least| least.len() <= held.len())
                .or(Some(held));
        }
        // The rarest word of the printing says which longer literals can hold it.
        for &(i, _) in rare.into_iter().flatten().take(MOST) {
            let own = &self.all[i].letters;
            if own.len() > text.len() {
                for at in (0..=own.len() - text.len())
                    .filter(|&at| own[at..].starts_with(text))
                    .take(4)
                {
                    out.push(Match {
                        literal: i,
                        in_print: 0,
                        in_literal: at,
                        len: text.len(),
                    });
                }
            }
        }
        out
    }
}

/// The sources with the letters of some literals changed, and the letters each has then.
fn changed(
    world: &Project,
    all: &[Literal],
    chosen: &[usize],
) -> (HashMap<FileId, String>, HashMap<usize, Vec<char>>) {
    let mut nth: HashMap<&[char], usize> = HashMap::new();
    let mut now = HashMap::new();
    let mut edits: HashMap<FileId, Vec<(usize, char, char)>> = HashMap::new();
    for &i in chosen {
        let one = &all[i];
        let k = nth.entry(&one.letters).or_default();
        let whole = world.text_of(one.file).unwrap_or_default();
        let blend = one
            .letters
            .iter()
            .fold(0xCBF2_9CE4_8422_2325, |sum: u64, c| {
                (sum ^ u64::from(u32::from(*c))).wrapping_mul(0x100_0000_01B3)
            });
        let mut text = one.letters.clone();
        for (n, &at) in one.at.iter().enumerate() {
            let old = whole[at..].chars().next().unwrap_or(' ');
            let new = other_letter(old, n, *k, blend);
            if new != old {
                edits.entry(one.file).or_default().push((at, old, new));
                text[n] = new.to_lowercase().next().unwrap_or(new);
            }
        }
        *k += 1;
        now.insert(i, text);
    }
    let sources = edits
        .into_iter()
        .map(|(id, mut list)| {
            list.sort_unstable_by_key(|edit| edit.0);
            let old = world.text_of(id).unwrap_or_default();
            let mut text = String::with_capacity(old.len());
            let mut from = 0;
            for (at, was, new) in list {
                text.push_str(&old[from..at]);
                text.push(new);
                from = at + was.len_utf8();
            }
            text.push_str(&old[from..]);
            (id, text)
        })
        .collect();
    (sources, now)
}

/// How many more layouts a build may pay for, and for how long they may start: as long as the first one took, or this.
/// The compiler keeps what did not change, so most take a few hundredths of the first.
const LAYOUTS: usize = 128;
const LEAST: Duration = Duration::from_secs(2);

/// The most literals left out because the compiler names their place in its error.
const BLAMED: usize = 4;

/// For each glyph an expression printed: the literal and the letter in it that wrote it, as far as another layout shows.
fn handed(
    world: &Project,
    glyphs: &[Glyph],
    by_span: &HashMap<Span, Vec<Printing>>,
    all: &[Literal],
    took: Duration,
) -> HashMap<usize, (usize, usize)> {
    let index = Index::of(all);
    let mut spans: Vec<&Span> = by_span.keys().collect();
    spans.sort_by_key(|span| by_span[span][0].glyphs[0]);
    let found: Vec<(&Span, Vec<Vec<Match>>)> = spans
        .into_iter()
        .map(|span| {
            (
                span,
                by_span[span]
                    .iter()
                    .map(|print| {
                        if print.letters.iter().any(|c| wordy(*c)) {
                            index.matches(print)
                        } else {
                            vec![]
                        }
                    })
                    .collect(),
            )
        })
        .collect();
    let wanted: HashSet<usize> = found
        .iter()
        .flat_map(|(_, each)| each.iter().flatten().map(|m| m.literal))
        .collect();
    let mut wanted: Vec<usize> = wanted.into_iter().collect();
    wanted.sort_unstable();
    // Another wording of a key changes the document or breaks it, so the keys are tried last and by themselves.
    let (names, texts): (Vec<usize>, Vec<usize>) = wanted.into_iter().partition(|&i| all[i].key);
    let mut out: HashMap<usize, (usize, usize)> = HashMap::new();
    let (start, mut layouts) = (Instant::now(), 0);
    let mut pending = vec![names, texts];
    while let Some(next) = (0..pending.len()).max_by_key(|&i| {
        (
            pending[i].first().is_some_and(|&one| !all[one].key),
            pending[i].len(),
        )
    }) {
        let chosen = pending.swap_remove(next);
        if chosen.is_empty()
            || layouts >= LAYOUTS
            || layouts > 0 && start.elapsed() > LEAST.max(took)
        {
            continue;
        }
        layouts += 1;
        let (sources, now) = changed(world, all, &chosen);
        let doc = match world.again(sources) {
            Ok(doc) => doc,
            Err(places) => {
                // One of these is no text but a key, a colour or a file's name. The others may still tell.
                let blamed = |i: &usize| {
                    places.iter().any(|(id, range)| {
                        *id == all[*i].file && range.contains(&all[*i].range.start)
                    })
                };
                let (bad, rest): (Vec<usize>, Vec<usize>) = chosen.iter().partition(|i| blamed(i));
                if !bad.is_empty() && bad.len() <= BLAMED && !rest.is_empty() {
                    pending.push(rest);
                } else if chosen.len() > 1 {
                    let (a, b) = chosen.split_at(chosen.len() / 2);
                    pending.extend([b.to_vec(), a.to_vec()]);
                }
                continue;
            }
        };
        let second = printed(&doc);
        let again = printings(&second, |glyph| by_span.contains_key(&glyph.span));
        for (span, each) in &found {
            let before = &by_span[span];
            let Some(after) = again.get(span) else {
                continue;
            };
            let alike = |n: usize| {
                before.get(n).map(|a| a.letters.len()) == after.get(n).map(|b| b.letters.len())
            };
            for (n, print) in before.iter().enumerate() {
                // What the same printing shows now, else what any does, unless one still shows the old letters: that one may
                // be this one.
                let shows = |b: &Printing, m: &Match, text: &[char]| {
                    b.letters.len() == print.letters.len()
                        && b.letters[m.in_print..m.in_print + m.len] == *text
                };
                let fitting = |here: bool| {
                    let fits = each[n].iter().filter(|m| {
                        let Some(own) = now.get(&m.literal) else {
                            return false;
                        };
                        let new = &own[m.in_literal..m.in_literal + m.len];
                        let old = &print.letters[m.in_print..m.in_print + m.len];
                        new != old
                            && if here {
                                shows(&after[n], m, new)
                            } else {
                                after.iter().any(|b| shows(b, m, new))
                                    && !after.iter().any(|b| shows(b, m, old))
                            }
                    });
                    fits.copied().collect::<Vec<Match>>()
                };
                let mut fits =
                    if before.len() == after.len() && (n.saturating_sub(1)..n + 2).all(alike) {
                        fitting(true)
                    } else {
                        vec![]
                    };
                if fits.is_empty() {
                    fits = fitting(false);
                }
                fits.sort_by_key(|m| (std::cmp::Reverse(m.len), m.literal));
                let first = out.len();
                let owner: Vec<usize> = print
                    .glyphs
                    .iter()
                    .flat_map(|&g| match &glyphs[g].text {
                        Shown::Letters(own) => vec![g; own.len()],
                        Shown::Image(_) => vec![],
                    })
                    .collect();
                let mut told = vec![false; print.letters.len()];
                for (k, m) in fits.iter().enumerate() {
                    let range = m.in_print..m.in_print + m.len;
                    // Two literals that both fit, as single letters may, tell nothing.
                    let twin = fits.iter().enumerate().any(|(j, o)| {
                        j != k
                            && o.in_print == m.in_print
                            && o.len == m.len
                            && o.literal != m.literal
                    });
                    if twin || told[range.clone()].iter().any(|t| *t) {
                        continue;
                    }
                    for i in range.clone() {
                        told[i] = true;
                        out.entry(owner[i])
                            .or_insert((m.literal, m.in_literal + i - m.in_print));
                    }
                }
                // A hyphen or a full stop between told letters goes with them.
                let mut last = None;
                let signs = if out.len() > first {
                    &print.glyphs[..]
                } else {
                    &[]
                };
                for &g in signs {
                    match out.get(&g) {
                        Some(told) => last = Some(*told),
                        None if weight(&glyphs[g]) == 0 => {
                            last.map(|told| out.insert(g, told));
                        }
                        None => last = None,
                    }
                }
            }
        }
    }
    out
}

/// Whether an expression stands in a sentence as a name does (`The #plant pump`): text of its own beside it, and no
/// parameter or loop variable in it, whose value another line gives.
fn is_in_sentence(source: &Source, span: Span) -> bool {
    let Some(node) = source.find(span) else {
        return false;
    };
    let mut names = Vec::new();
    let mut pending = vec![node.clone()];
    while let Some(n) = pending.pop() {
        if n.kind() == SyntaxKind::Ident {
            names.push(&source.text()[n.range()]);
        }
        pending.extend(n.children());
    }
    let mut above = node.parent();
    while let Some(n) = above {
        let bound = match n.kind() {
            SyntaxKind::Closure => n.children().find(|c| c.kind() == SyntaxKind::Params),
            SyntaxKind::ForLoop => n
                .children()
                .find(|c| matches!(c.kind(), SyntaxKind::Ident | SyntaxKind::Destructuring)),
            _ => None,
        };
        let mut pending: Vec<LinkedNode> = bound.into_iter().collect();
        while let Some(n) = pending.pop() {
            if n.kind() == SyntaxKind::Ident && names.contains(&&source.text()[n.range()]) {
                return false;
            }
            pending.extend(n.children());
        }
        above = n.parent();
    }
    if node.parent_kind() != Some(SyntaxKind::Markup) {
        return false;
    }
    let (mut before, mut after) = (node.prev_sibling(), node.next_sibling());
    while let Some(n) = before {
        match n.kind() {
            SyntaxKind::Parbreak => break,
            SyntaxKind::Text if source.text()[n.range()].chars().any(wordy) => return true,
            _ => before = n.prev_sibling(),
        }
    }
    while let Some(n) = after {
        match n.kind() {
            SyntaxKind::Parbreak => break,
            SyntaxKind::Text if source.text()[n.range()].chars().any(wordy) => return true,
            _ => after = n.next_sibling(),
        }
    }
    false
}

/// Where the paragraph begins that byte `at` stands in: after the last blank line before it.
fn paragraphs(source: &Source) -> Vec<usize> {
    let mut out = vec![0];
    let mut at = 0;
    for line in source.text().split_inclusive('\n') {
        at += line.len();
        if line.trim().is_empty() {
            out.push(at);
        }
    }
    out
}

/// The furthest apart two pieces of a paragraph are looked for, in glyph runs.
const REACH: usize = 24;

/// The origin of each glyph, None where the page says nothing of it.
pub fn origins(world: &Project, glyphs: &[Glyph], took: Duration) -> Vec<Option<Origin>> {
    let mut read: Vec<&Source> = world.read_sources();
    read.sort_by_key(|source| source.id().vpath().get_without_slash().to_owned());
    let nodes = Nodes::of(&read);
    let line = |id: FileId, at: usize| world.line_of(id, at).map(|row| row + 1);
    // The byte a glyph names, and whether the source writes it there.
    let place = |glyph: &Glyph| -> Option<(FileId, usize, bool)> {
        let id = glyph.span.id()?;
        let source = world.sources.get(&id)?;
        let Some(Node { range, kind, .. }) = nodes.0.get(&glyph.span) else {
            let range = world.range(glyph.span)?;
            let at = range.start + glyph.offset;
            return Some((id, if at < range.end { at } else { range.start }, true));
        };
        let Shown::Letters(own) = &glyph.text else {
            return Some((id, range.start, true));
        };
        let quote = usize::from(*kind == SyntaxKind::Str);
        let at = range.start + glyph.offset + quote;
        let same = || {
            source
                .text()
                .get(at..range.end)
                .is_some_and(|rest| letters(rest).next() == own.first().copied())
        };
        use SyntaxKind::*;
        let plain = matches!(
            kind,
            Text | Linebreak
                | Escape
                | Shorthand
                | SmartQuote
                | Link
                | MathText
                | MathShorthand
                | MathPrimes
                | RawTrimmed
                | RawDelim
        );
        let written = plain || matches!(kind, Str | MathIdent) && same();
        let at = if written && at < range.end && source.text().is_char_boundary(at) {
            at
        } else {
            range.start
        };
        Some((id, at, written))
    };
    let places: Vec<_> = glyphs.iter().map(place).collect();
    let by_span = {
        let calls: HashSet<Span> = glyphs
            .iter()
            .zip(&places)
            .filter(|(g, p)| matches!(g.text, Shown::Letters(_)) && p.is_none_or(|p| !p.2))
            .map(|(g, _)| g.span)
            .collect();
        printings(glyphs, |glyph| calls.contains(&glyph.span))
    };
    let mut all = Vec::new();
    let mut names = HashSet::new();
    read.iter().for_each(|source| keys(source, &mut names));
    for source in &read {
        literals(source, &names, &mut all);
    }
    let data = world.read_data(&DATA, DATA_LIMIT);
    for &id in &data {
        values(id, world.text_of(id).unwrap_or_default(), &mut all);
    }
    let from = if by_span.is_empty() {
        HashMap::new()
    } else {
        handed(world, glyphs, &by_span, &all, took)
    };
    // A value of a data file is said to come from the line that names the file.
    let loads: HashMap<FileId, Option<(FileId, usize)>> = data
        .iter()
        .map(|&id| {
            (
                id,
                named_by(
                    &all,
                    world,
                    &[id.vpath().get_without_slash().to_owned()],
                    id,
                    None,
                )
                .and_then(|(file, at)| Some((file, line(file, at)?))),
            )
        })
        .collect();
    let writer = |literal: usize, letter: usize| {
        let one = &all[literal];
        loads
            .get(&one.file)
            .copied()
            .unwrap_or_else(|| Some((one.file, line(one.file, one.at[letter])?)))
    };
    let mut named: HashMap<Span, bool> = HashMap::new();
    let mut out: Vec<Option<Origin>> = Vec::with_capacity(glyphs.len());
    for (i, (glyph, place)) in glyphs.iter().zip(&places).enumerate() {
        // The compiler names no place, as for a string cast to a text: the trial alone tells its line.
        if place.is_none() {
            out.push(from.get(&i).and_then(|&(literal, letter)| {
                let (file, line) = writer(literal, letter)?;
                Some(Origin {
                    file,
                    line,
                    how: How::Handed,
                    other: None,
                })
            }));
            continue;
        }
        out.push(place.and_then(|(file, at, written)| {
            let row = line(file, at)?;
            if let Shown::Image(data) = glyph.text {
                let own = nodes.0.get(&glyph.span).map(|node| node.range.clone());
                let writer = data
                    .map(|data| world.image_paths(data))
                    .and_then(|names| named_by(&all, world, &names, file, own));
                return Some(
                    match writer.and_then(|(id, at)| Some((id, line(id, at)?))) {
                        Some(place) => Origin {
                            file: place.0,
                            line: place.1,
                            how: How::Handed,
                            other: Some((file, row)),
                        },
                        None => Origin {
                            file,
                            line: row,
                            how: How::Written,
                            other: None,
                        },
                    },
                );
            }
            let Some(writer) = from
                .get(&i)
                .and_then(|&(literal, letter)| writer(literal, letter))
            else {
                let math = nodes
                    .0
                    .get(&glyph.span)
                    .is_some_and(|node| node.kind == SyntaxKind::MathIdent);
                return Some(Origin {
                    file,
                    line: row,
                    how: if written || math {
                        How::Written
                    } else {
                        How::Called
                    },
                    other: None,
                });
            };
            let sentence = *named
                .entry(glyph.span)
                .or_insert_with(|| is_in_sentence(&world.sources[&file], glyph.span));
            Some(if sentence {
                Origin {
                    file,
                    line: row,
                    how: How::Called,
                    other: Some(writer),
                }
            } else {
                Origin {
                    file: writer.0,
                    line: writer.1,
                    how: How::Handed,
                    other: Some((file, row)).filter(|call| *call != writer),
                }
            })
        }));
    }
    called_in_text(world, &nodes, glyphs, &places, &mut out);
    beside(glyphs, &mut out);
    out
}

/// The one string that names an image's file, unless the call that draws the image names a file itself. Files of the same
/// bytes are one image to the compiler, so all their names count.
fn named_by(
    all: &[Literal],
    world: &Project,
    names: &[String],
    file: FileId,
    own: Option<Range<usize>>,
) -> Option<(FileId, usize)> {
    let of = |one: &Literal, name: &str| {
        let text = world
            .sources
            .get(&one.file)
            .map_or("", |source| &source.text()[one.range.clone()]);
        let path = text
            .trim_matches('"')
            .trim_start_matches("./")
            .trim_start_matches("../")
            .trim_start_matches('/');
        text.starts_with('"')
            && !path.is_empty()
            && (name == path
                || name
                    .strip_suffix(path)
                    .is_some_and(|head| head.ends_with('/')))
    };
    let naming: Vec<&Literal> = all
        .iter()
        .filter(|one| names.iter().any(|name| of(one, name)))
        .collect();
    let itself = own.is_some_and(|own| {
        naming
            .iter()
            .any(|one| one.file == file && own.contains(&one.range.start))
    });
    match naming[..] {
        [one] if !itself => Some((one.file, one.range.start)),
        _ => None,
    }
}

/// Text of a paragraph is printed in the order it is written. What stands between two pieces of one paragraph and was
/// written elsewhere was therefore printed by an expression written between them.
fn called_in_text(
    world: &Project,
    nodes: &Nodes,
    glyphs: &[Glyph],
    places: &[Option<(FileId, usize, bool)>],
    out: &mut [Option<Origin>],
) {
    let mut starts: HashMap<FileId, Vec<usize>> = HashMap::new();
    let mut runs: Vec<(Range<usize>, FileId, (usize, usize))> = Vec::new();
    for place in places.iter().enumerate() {
        let (i, Some((file, at, _))) = place else {
            continue;
        };
        if !world.sources.contains_key(file) {
            continue;
        }
        let (file, at) = (*file, *at);
        let known = starts
            .entry(file)
            .or_insert_with(|| paragraphs(&world.sources[&file]));
        let within = nodes.0.get(&glyphs[i].span).map_or(0, |node| node.within);
        let paragraph = (
            within,
            known[known.partition_point(|start| *start <= at) - 1],
        );
        match runs.last_mut() {
            Some((range, id, start))
                if *id == file
                    && *start == paragraph
                    && glyphs[range.start].page == glyphs[i].page =>
            {
                range.end = i + 1
            }
            _ => runs.push((i..i + 1, file, paragraph)),
        }
    }
    let mut last: HashMap<(FileId, (usize, usize)), usize> = HashMap::new();
    let mut gaps = Vec::new();
    for (n, (_, file, paragraph)) in runs.iter().enumerate() {
        if let Some(before) = last.insert((*file, *paragraph), n)
            && n - before <= REACH
        {
            gaps.push((n - before, before, n));
        }
    }
    gaps.sort_unstable();
    for (_, before, after) in gaps {
        let (file, end) = (runs[before].1, places[runs[before].0.end - 1].map(|p| p.1));
        let (Some(end), Some(start)) = (end, places[runs[after].0.start].map(|p| p.1)) else {
            continue;
        };
        let source = &world.sources[&file];
        let Some(between) = source.text().get(end..start) else {
            continue;
        };
        let Some(row) = between
            .find('#')
            .and_then(|at| source.lines().byte_to_line(end + at))
        else {
            continue;
        };
        for (glyph, origin) in glyphs
            .iter()
            .zip(out.iter_mut())
            .take(runs[after].0.start)
            .skip(runs[before].0.end)
        {
            match origin {
                Some(origin)
                    if origin.other.is_none() && (origin.file, origin.line) != (file, row + 1) =>
                {
                    origin.other = Some((file, row + 1));
                }
                // The marker of the next item stands there too, but it is no word.
                None if matches!(&glyph.text, Shown::Letters(own) if own.iter().any(|c| c.is_alphabetic())) =>
                {
                    *origin = Some(Origin {
                        file,
                        line: row + 1,
                        how: How::Called,
                        other: None,
                    });
                }
                _ => {}
            }
        }
    }
}

/// A marker or a number that the compiler gives no place takes that of the text beside it, on its row: the next one, as
/// a marker stands before its text, else the one before.
fn beside(glyphs: &[Glyph], out: &mut [Option<Origin>]) {
    let level = |a: &Glyph, b: &Glyph| {
        let overlap = a.rect[3].min(b.rect[3]) - a.rect[1].max(b.rect[1]);
        a.page == b.page && overlap > 0.5 * (a.rect[3] - a.rect[1]).min(b.rect[3] - b.rect[1])
    };
    let known: Vec<Option<Origin>> = out.to_vec();
    let mut next: Option<usize> = None;
    let mut found: Vec<Option<usize>> = vec![None; glyphs.len()];
    for i in (0..glyphs.len()).rev() {
        if known[i].is_some() {
            next = Some(i);
        } else if let Some(n) = next
            && level(&glyphs[i], &glyphs[n])
        {
            found[i] = Some(n);
        }
    }
    let mut last: Option<usize> = None;
    for i in 0..glyphs.len() {
        if known[i].is_some() {
            last = Some(i);
            continue;
        }
        if found[i].is_none()
            && let Some(n) = last
            && level(&glyphs[i], &glyphs[n])
        {
            found[i] = Some(n);
        }
        out[i] = found[i].and_then(|n| known[n]).map(|origin| Origin {
            how: How::Beside,
            ..origin
        });
    }
}

/// How many letters and digits a glyph prints; a sign and an image none.
pub fn weight(glyph: &Glyph) -> usize {
    match &glyph.text {
        Shown::Letters(own) => own.iter().filter(|c| wordy(**c)).count(),
        Shown::Image(_) => 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tests::project;

    /// Each run of text a project prints, in the order of the layout: its letters, and the file, the line, the way it was
    /// found and the second line, None where nothing is said of it.
    type Said = (
        String,
        Option<(String, usize, How, Option<(String, usize)>)>,
    );

    fn said(files: &[(&str, &str)]) -> Vec<Said> {
        let world = project(files);
        let doc = typst::compile::<PagedDocument>(&world).output.unwrap();
        let glyphs = printed(&doc);
        let name = |id: FileId| id.vpath().get_without_slash().to_owned();
        let mut out: Vec<(usize, Said)> = Vec::new();
        for (glyph, origin) in glyphs
            .iter()
            .zip(origins(&world, &glyphs, Duration::from_secs(60)))
        {
            let about = origin.map(|o| {
                (
                    name(o.file),
                    o.line,
                    o.how,
                    o.other.map(|(id, line)| (name(id), line)),
                )
            });
            let text: String = match &glyph.text {
                Shown::Letters(own) => own.iter().collect(),
                Shown::Image(_) => "<image>".into(),
            };
            match out.last_mut() {
                Some((item, (letters, last))) if *item == glyph.item && *last == about => {
                    letters.push_str(&text)
                }
                _ => out.push((glyph.item, (text, about))),
            }
        }
        out.into_iter().map(|(_, one)| one).collect()
    }

    /// What is said of the first run with these letters.
    fn of(found: &[Said], letters: &str) -> (String, usize, How, Option<(String, usize)>) {
        let one = found.iter().find(|(own, _)| own == letters);
        one.unwrap_or_else(|| panic!("{letters} is not among {found:?}"))
            .1
            .clone()
            .expect(letters)
    }

    const TEMPLATE: &str = "#let conf(title: \"\", by: (), doc) = {\n  text(17pt, strong(title))\n  [ by #by.join(\", \")]\n  doc\n}\n";

    /// A title is written where the manuscript gives it, not where the template sets it, however long it is.
    #[test]
    fn a_string_handed_to_a_template_is_the_manuscripts() {
        let main = "#import \"t.typ\": conf\n#show: conf.with(\n  title: \"Heat pumps in old houses\",\n  by: (\"Ada\",\n    \"Grace\"),\n)\nBody.";
        let found = said(&[("main.typ", main), ("t.typ", TEMPLATE)]);
        for (letters, line) in [("heatpumpsinoldhouses", 3), ("body.", 7)] {
            let (file, at, _, _) = of(&found, letters);
            assert_eq!((file.as_str(), at), ("main.typ", line), "{letters}");
        }
        assert_eq!(of(&found, "ada,").1, 4);
        assert_eq!(of(&found, "grace").1, 5);
    }

    /// Equal strings are told apart: each prints where its own line is handed on.
    #[test]
    fn equal_strings_keep_their_own_lines() {
        let main =
            "#let card(name) = [Name: #name \\ ]\n#card(\"Kim\")\n#card(\"Lee\")\n#card(\"Kim\")";
        let found = said(&[("main.typ", main)]);
        let lines: Vec<_> = found
            .iter()
            .filter(|(own, _)| own == "kim")
            .map(|(_, about)| about.as_ref().unwrap().1)
            .collect();
        assert_eq!(lines, [2, 4]);
    }

    /// A name in a sentence belongs to the sentence, and the line that gives its value is told beside it.
    #[test]
    fn a_name_in_a_sentence_is_the_sentences() {
        let found = said(&[(
            "main.typ",
            "#let plant = \"Riverside\"\n\nThe #plant pump runs.",
        )]);
        assert_eq!(
            of(&found, "riverside"),
            (
                "main.typ".into(),
                3,
                How::Called,
                Some(("main.typ".into(), 1))
            )
        );
    }

    /// Strings that the document compares or looks up by change what it says, or break it, when they are changed. The
    /// others are still told.
    #[test]
    fn keys_do_not_hide_the_text_beside_them() {
        let main = "#let words = (de: \"Kapitel\", en: \"Chapter\")\n#let head(lang, kind) = {\n  if kind not in (\"plain\", \"wide\") { panic(\"no kind\") }\n  [#words.at(lang)]\n}\n#head(\"en\", \"wide\")\n#let show-it(name) = [#name]\n#show-it(\"Turbine\")";
        let found = said(&[("main.typ", main)]);
        assert_eq!(of(&found, "chapter").1, 1);
        assert_eq!(of(&found, "turbine").1, 8);
    }

    /// The value of a data file comes from the line that names the file.
    #[test]
    fn a_value_of_a_data_file_is_the_line_that_reads_it() {
        let main = "#let rows = csv(\"d.csv\")\n\n#table(columns: 2, ..rows.flatten())";
        let found = said(&[("main.typ", main), ("d.csv", "pump,42\nvalve,17\n")]);
        for letters in ["pump", "valve", "42"] {
            assert_eq!(of(&found, letters).1, 1, "{letters}");
        }
    }

    /// An image that a template draws is the line that names its file. Two files of the same bytes are one image to the
    /// compiler: the call that names either stays the image's line.
    #[test]
    fn an_image_is_where_its_file_is_named() {
        let svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"9\" height=\"9\"><rect width=\"9\" height=\"9\"/></svg>";
        let other = svg.replace("9", "8");
        let main =
            "#let logo(path) = image(path)\n#logo(\"a.svg\")\n#image(\"b.svg\")\n#image(\"c.svg\")";
        let found = said(&[
            ("main.typ", main),
            ("a.svg", &other),
            ("b.svg", svg),
            ("c.svg", svg),
        ]);
        let lines: Vec<_> = found
            .iter()
            .map(|(_, about)| about.as_ref().unwrap().1)
            .collect();
        assert_eq!(lines, [2, 3, 4]);
    }

    /// The header of a page and its footer are no paragraph: the text between them was not printed by the header.
    #[test]
    fn a_page_between_header_and_footer_is_not_the_headers() {
        let main = "#let plant = \"Riverside\"\n#set page(header: [Left #h(1fr) #plant], footer: [Foot #h(1fr) end])\n\nBody text.";
        let found = said(&[("main.typ", main)]);
        assert_eq!(
            of(&found, "bodytext."),
            ("main.typ".into(), 4, How::Written, None)
        );
    }

    /// Whatever strings a document hands to its functions, and however often it repeats them, a line is never named that
    /// did not write what is printed. Strings are made from few words, so that most are part of another.
    #[test]
    fn no_other_line_is_ever_said_to_have_written_a_string() {
        let mut state = 7u64;
        let mut next = |n: usize| {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 33) as usize % n
        };
        let mut told = 0;
        for _ in 0..40 {
            let mut main = String::from(
                "#let a(x) = [#x\\ ]\n#let b(x) = strong(x) + linebreak()\n#let c(x) = [#x.at(0)\\ #x.at(1)\\ ]\n",
            );
            // The line of each printed string, in the order of the page.
            let mut wrote = Vec::new();
            for line in 4..4 + 3 + next(12) {
                let mut text = || {
                    let words: Vec<_> = (0..1 + next(3))
                        .map(|_| ["heat", "pump", "a", "7", "on", "펌프", "load"][next(7)])
                        .collect();
                    words.join(" ")
                };
                let (one, two) = (text(), text());
                match next(3) {
                    0 => main += &format!("#a(\"{one}\")\n"),
                    1 => main += &format!("#b(\"{one}\")\n"),
                    _ => main += &format!("#c((\"{one}\", \"{two}\"))\n"),
                }
                let twice = main.lines().last().unwrap().starts_with("#c");
                wrote.extend(std::iter::repeat_n(line, 1 + usize::from(twice)));
            }
            let world = project(&[("main.typ", &main)]);
            let doc = typst::compile::<PagedDocument>(&world).output.unwrap();
            let glyphs = printed(&doc);
            let known = origins(&world, &glyphs, Duration::from_secs(60));
            let mut rows: Vec<(f64, Vec<Origin>)> = Vec::new();
            for (glyph, origin) in glyphs.iter().zip(known) {
                if rows
                    .last()
                    .is_none_or(|(top, _)| (top - glyph.rect[1]).abs() > 5.)
                {
                    rows.push((glyph.rect[1], vec![]));
                }
                rows.last_mut().unwrap().1.extend(origin);
            }
            assert_eq!(rows.len(), wrote.len(), "{main}");
            for ((_, origins), line) in rows.iter().zip(&wrote) {
                for origin in origins.iter().filter(|origin| origin.how == How::Handed) {
                    assert_eq!(origin.line, *line, "{main}");
                    told += 1;
                }
            }
        }
        assert!(told > 2000, "only {told} letters were told");
    }
}
