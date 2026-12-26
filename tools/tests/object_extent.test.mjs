/** Which part of a page belongs to a caption or an equation's number, on pages drawn cell by cell. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { targetsOn } from '../../src/limn/viewer/js/pdf/rules-caption.ts';
import { objectExtent } from '../../src/limn/viewer/js/pdf/rules-object-extent.ts';
import { drawnParts, inkBands, inkWithin, withoutInk } from '../../src/limn/viewer/js/pdf/rules-page-ink.ts';

const WIDTH = 600;
const HEIGHT = 800;

/** A page to print on: rows of text leave their ink, and `box` and `fill` draw. */
class Page {
  rows = [];
  grid = { width: WIDTH, height: HEIGHT, cell: 1, dark: new Uint8Array(WIDTH * HEIGHT) };
  /** Darken a rectangle. */
  fill(left, top, right, bottom) {
    for (let y = top; y < bottom; y++) this.grid.dark.fill(1, y * WIDTH + left, y * WIDTH + right);
    return this;
  }
  /** Draw a frame one point wide. */
  box(left, top, right, bottom) {
    this.fill(left, top, right, top + 1).fill(left, bottom - 1, right, bottom);
    return this.fill(left, top, left + 1, bottom).fill(right - 1, top, right, bottom);
  }
  /** Print a line; each letter leaves a stroke. */
  text(printed, left, base, right = left + 5 * printed.length, size = 10) {
    this.rows.push({ text: printed.toLowerCase(), printed, left, right, base, size, turn: 0 });
    for (let x = Math.ceil(left); x < right - 1; x += 3) this.fill(x, base - 7, x + 1, base);
    return this;
  }
  /** Print body text over the column from 72 to 528. */
  body(base, count = 3) {
    for (let index = 0; index < count; index++)
      this.text('Body text that runs from one edge of the column to the other,', 72, base + 14 * index, 528);
    return this;
  }
  /** The extent of the target with this kind and number. */
  extent(kind, number) {
    const targets = targetsOn(this.rows, WIDTH);
    const target = targets.find((one) => one.kind === kind && one.printed === number);
    assert.ok(target, kind + ' ' + number + ' among ' + JSON.stringify(targets));
    return objectExtent(this.rows, this.grid, targets, target, WIDTH, HEIGHT);
  }
}

/** Check an area against its edges, each within three points. */
function near(area, [left, top, right, bottom]) {
  assert.ok(area, 'an area');
  const found = [area.left, area.top, area.right, area.bottom];
  assert.ok(
    [left, top, right, bottom].every((edge, at) => Math.abs(edge - found[at]) <= 3),
    JSON.stringify(found) + ' is not ' + JSON.stringify([left, top, right, bottom]),
  );
}

/** The lines of a table without rules: three columns, `count` lines from `base`. */
function cells(page, base, count) {
  for (let index = 0; index < count; index++)
    for (const left of [200, 290, 380]) page.text('cell ' + index, left, base + 14 * index);
  return page;
}

test('a figure is its drawing and its caption, over or under it, without the text around', () => {
  const under = new Page().body(100).box(150, 160, 450, 300).text('Figure 1: A plot', 250, 320).body(360);
  near(under.extent('figure', '1').area, [150, 160, 450, 323]);
  assert.equal(under.extent('figure', '1').marked.length, 1);
  const over = new Page().body(100).text('Figure 1: A plot', 250, 160).box(150, 170, 450, 300).body(330);
  near(over.extent('figure', '1').area, [150, 150, 450, 300]);
});

test('a figure set into the text leaves the text beside it out', () => {
  const page = new Page().body(100).box(360, 160, 520, 260).text('Figure 1: A plot', 380, 280);
  for (let base = 165; base < 300; base += 14) page.text('Text beside the plot, set to one width', 72, base, 340);
  near(page.body(312).extent('figure', '1').area, [360, 160, 520, 283]);
});

test('two drawings side by side go each with its own caption', () => {
  const page = new Page().body(100).box(80, 160, 280, 260).box(320, 160, 520, 260);
  page.text('Figure 1: Left', 140, 280).text('Figure 2: Right', 380, 280).body(320);
  near(page.extent('figure', '1').area, [80, 160, 280, 283]);
  near(page.extent('figure', '2').area, [320, 160, 520, 283]);
});

test('drawings with captions under them, one after the other, are not mistaken for each other', () => {
  const page = new Page();
  for (const at of [0, 1, 2])
    page.box(150, 60 + 200 * at, 450, 200 + 200 * at).text('Figure ' + (at + 1) + ': A plot', 250, 215 + 200 * at);
  for (const at of [0, 1, 2])
    near(page.extent('figure', String(at + 1)).area, [150, 60 + 200 * at, 450, 218 + 200 * at]);
});

test('a table runs from its caption over its rules and rows to the text after it, with its notes', () => {
  const page = new Page().body(100).text('Table 1: Errors', 250, 160);
  page.fill(190, 168, 420, 169).fill(190, 240, 420, 241);
  cells(page, 182, 4).text('* The mean of ten runs', 190, 252).body(290);
  near(page.extent('table', '1').area, [190, 150, 420, 255]);
});

test('a table without rules is told by its columns', () => {
  const page = cells(new Page().body(100).text('Table 1: Errors', 250, 160), 182, 5).body(280);
  near(page.extent('table', '1').area, [200, 150, 410, 241]);
});

test('a caption under its table is not given what follows a heading', () => {
  const page = cells(new Page().body(100).box(190, 150, 420, 210), 164, 3).text('Table 1: Errors', 250, 224);
  page.text('4', 72, 270, 80, 14).text('The next section', 100, 270, 220, 14).box(190, 300, 420, 340).body(370);
  near(page.extent('table', '1').area, [190, 150, 420, 227]);
});

test('a caption whose table is on the next page has no extent, and is marked all the same', () => {
  const page = cells(new Page().body(100).box(150, 600, 450, 700), 620, 4).text('Table 1: Errors', 250, 715);
  const { area, marked } = page.extent('table', '1');
  assert.equal(area, null);
  assert.equal(marked.length, 1);
});

test('all lines of a caption are marked, also where the text of the page is set wider apart', () => {
  const page = new Page().body(60, 2).box(150, 120, 450, 260);
  page.text('Figure 1: A caption that is long enough to run over the whole width of the', 72, 280, 528);
  page.text('column and over a second line that is as full as the first, and even over', 72, 292, 528);
  page.text('a third.', 72, 304).body(340);
  for (let index = 0; index < 8; index++)
    page.text('Body text that is set with a wide pitch in this column of the page', 72, 420 + 28 * index, 528);
  assert.equal(page.extent('figure', '1').marked.length, 3);
});

test('an equation is all its lines and its number, and the blank before the number is told', () => {
  const page = new Page().body(100);
  page.text('a = b + c', 200, 170).text('= d + e', 215, 188).text('= f', 215, 206).text('(1)', 513, 188);
  const { area, marked, blank } = page.body(250).extent('equation', '1');
  near(area, [200, 163, 528, 206]);
  near(marked[0], [513, 178, 528, 191]);
  assert.ok(blank.left >= 240 && blank.right <= 515, JSON.stringify(blank));
});

test('equations under one another are told apart, and text between two belongs to neither', () => {
  const page = new Page().body(100);
  page.text('a = b', 200, 170).text('(1)', 513, 170).text('c = d', 200, 190).text('(2)', 513, 190);
  page.text('Since f(0) = 0, we also have', 72, 212).text('e = f', 200, 236).text('(3)', 513, 236).body(280);
  near(page.extent('equation', '1').area, [200, 163, 528, 173]);
  near(page.extent('equation', '2').area, [200, 180, 528, 193]);
  near(page.extent('equation', '3').area, [200, 227, 528, 239]);
});

test('a number on the left belongs to the equation behind it', () => {
  const page = new Page().body(100).text('(1)', 72, 170).text('a = b', 240, 170);
  page.text('(2)', 72, 190).text('c = d', 240, 190).body(230);
  near(page.extent('equation', '1').area, [72, 160, 265, 173]);
  const { area, blank } = page.extent('equation', '2');
  near(area, [72, 180, 265, 193]);
  assert.ok(blank.left <= 90 && blank.right >= 235, JSON.stringify(blank));
});

test('an equation numbered only in its parts is all of them', () => {
  const page = new Page().body(100);
  page.text('a = b', 200, 170).text('(1a)', 508, 170).text('c = d', 200, 190).text('(1b)', 508, 190).body(230);
  const { area, marked, blank } = page.extent('equation', '1');
  near(area, [200, 163, 528, 193]);
  assert.equal(marked.length, 2);
  assert.ok(blank.left >= 220 && blank.right <= 512, JSON.stringify(blank));
});

test('a title centred under its label belongs to the caption', () => {
  const page = new Page().body(100).text('TABLE I', 282, 160, 318, 8);
  page.text('THE ORDER OF THE TESTS AND THE MEAN ERRORS OF ALL THE MODELS', 170, 170, 430, 8);
  page.fill(190, 178, 420, 179).fill(190, 250, 420, 251);
  const { area, marked } = cells(page, 192, 4).body(290).extent('table', 'I');
  assert.equal(marked.length, 2);
  near(area, [170, 150, 430, 251]);
});

test('a table over its caption is found low on a page where text follows the caption', () => {
  const page = cells(new Page().body(100).box(150, 560, 450, 660), 580, 4);
  page.text('Table 1: The errors of the two models in the tests', 175, 676, 425);
  page.text('See Table 1 for the errors.', 72, 696);
  const { area, marked } = page.extent('table', '1');
  assert.equal(marked.length, 1, 'the text under a centred caption is no line of it');
  near(area, [150, 560, 450, 679]);
});

test('a framed box beyond a heading is no part of the table over the caption', () => {
  const page = cells(new Page().body(60).box(72, 300, 528, 330).text('1.1 The errors', 72, 348), 380, 4);
  page.box(150, 360, 450, 440).text('Table 1: The errors', 250, 456).body(500);
  near(page.extent('table', '1').area, [150, 360, 450, 459]);
});

test('the notes of a double-spaced table all belong to it, and the text after a wider blank does not', () => {
  const page = new Page().body(60, 1);
  for (let base = 88; base < 200; base += 28)
    page.text('Body text that runs from edge to edge of the column here,', 72, base, 528);
  page.text('Table 1: Errors', 250, 260).fill(190, 270, 420, 271).fill(190, 296, 420, 297).fill(190, 382, 420, 383);
  page.text('case', 200, 290).text('error', 380, 290);
  for (const [at, base] of [312, 340, 368].entries()) page.text('cell ' + at, 200, base).text('1.' + at, 380, base);
  page.text('Note. All data are approximate.', 190, 400).text('* p < .05', 190, 422);
  for (let base = 470; base < 700; base += 28)
    page.text('Body text that runs from edge to edge of the column here,', 72, base, 528);
  near(page.extent('table', '1').area, [190, 250, 420, 425]);
});

test('a table goes on over the further lines of its long cells, and its lettered notes belong to it', () => {
  const page = new Page().body(60);
  page.text('Table 1: Commands', 250, 130).fill(150, 136, 470, 137);
  page.text('name', 152, 150).text('what it does', 250, 150).fill(150, 156, 470, 157);
  for (let at = 0; at < 4; at++) {
    const base = 172 + 40 * at;
    page.text('cmd' + at, 152, base).text('denotes the functions that this command is in-', 250, base, 470);
    page.text('voked with, and more words that fill the cell of it', 250, base + 12, 470);
    page.text('and end here', 250, base + 24);
  }
  page.fill(150, 324, 470, 325).text('aHere is the first note', 152, 338).text('bThe second one', 152, 350).body(400);
  near(page.extent('table', '1').area, [150, 120, 470, 353]);
});

test('a table without rules goes on past a line that only one of its columns has', () => {
  const page = cells(new Page().body(60).text('Table 1: Results', 250, 130), 150, 4);
  page.text('A longer example', 290, 206);
  cells(page, 230, 2).body(300);
  near(page.extent('table', '1').area, [200, 120, 410, 247]);
});

test('a table that fills its page is one table, however wide its columns of text are', () => {
  const page = new Page().text('Table 1: The packages this document uses', 200, 90).fill(60, 100, 540, 101);
  for (let index = 0; index < 20; index++) {
    const base = 120 + 28 * index;
    page.text('defines the commands that it is asked for', 60, base, 215).text('and a few words on it', 60, base + 12);
    page.text('has to be loaded before all the others', 365, base, 540).text('and a few words', 365, base + 12);
  }
  for (const top of [106, 245, 385, 525, 675]) page.fill(60, top, 540, top + 1);
  near(page.extent('table', '1').area, [60, 80, 540, 676]);
});

test('a caption whose first line a fraction breaks into pieces is whole', () => {
  const page = new Page().body(60).box(150, 120, 330, 260);
  page
    .text('Figure 1: The curve of the sine of 1', 150, 280, 330)
    .text('x and the segment that it nears', 328, 282, 470);
  page.body(320);
  near(page.extent('figure', '1').area, [150, 120, 470, 285]);
});

test('a caption smaller than the double-spaced text around it is whole', () => {
  const page = new Page();
  for (let base = 60; base < 170; base += 21)
    page.text('Body text that is set wide apart in this column here,', 72, base, 528, 12);
  page.text('Table 1. A caption that is long enough to run over the whole width of', 72, 200, 528, 10.9);
  page.text('the column to a second line.', 72, 221.6, 250, 10.9).fill(200, 229, 400, 230);
  page.text('case', 200, 246).text('error', 370, 246).fill(200, 252, 400, 253);
  for (const [at, base] of [268, 290, 312].entries()) page.text('run ' + at, 200, base).text('1.' + at, 370, base);
  page.fill(200, 320, 400, 321);
  for (let base = 360; base < 700; base += 21)
    page.text('Body text that is set wide apart in this column here,', 72, base, 528, 12);
  const { area, marked } = page.extent('table', '1');
  near(area, [72, 190, 528, 321]);
  assert.equal(marked.length, 2);
});

test('the title of a table set flush under its label is the caption, and not the text that ends its room', () => {
  const page = new Page().body(60).text('Table 1', 150, 130);
  page.text('A title long enough to look like a line of the text around the table,', 150, 142, 470);
  page.text('with a second line.', 150, 154).fill(150, 160, 470, 161);
  cells(page, 176, 4).fill(150, 224, 470, 225).body(270);
  const { area, marked } = page.extent('table', '1');
  near(area, [150, 120, 470, 225]);
  assert.equal(marked.length, 3);
});

test('the words along an axis do not turn a caption to the next drawing under it', () => {
  const page = new Page().body(60).box(200, 120, 400, 220).text('time (h)', 280, 232);
  page.text('Figure 1: A plot', 250, 252).box(200, 264, 400, 364).text('time (h)', 280, 376);
  page.text('Figure 2: A plot', 250, 396).body(430);
  near(page.extent('figure', '1').area, [200, 120, 400, 255]);
  near(page.extent('figure', '2').area, [200, 264, 400, 399]);
});

test('a table ends at its last rule where the drawing of a figure follows', () => {
  const page = new Page().body(60).text('Table 1: Errors', 250, 120);
  page.fill(190, 128, 420, 129).fill(190, 142, 420, 143).fill(190, 200, 420, 201);
  cells(page, 138, 1);
  cells(page, 156, 3).box(150, 215, 450, 330).text('Figure 1: A plot', 250, 350).body(380);
  near(page.extent('table', '1').area, [190, 110, 420, 201]);
  near(page.extent('figure', '1').area, [150, 215, 450, 353]);
  const apart = new Page().body(60).text('Table 1: Errors', 250, 120);
  apart.fill(190, 128, 420, 129).fill(190, 142, 420, 143).fill(190, 200, 420, 201);
  cells(apart, 138, 1);
  cells(apart, 156, 3).text('is the last line of a text.', 72, 218).box(150, 228, 450, 330);
  apart.text('Figure 1: A plot', 250, 350).body(380);
  near(apart.extent('table', '1').area, [190, 110, 420, 201]);
  near(apart.extent('figure', '1').area, [150, 228, 450, 353]);
});

test('text set beside a drawing bounds it where the caption ends lower than that text', () => {
  const page = new Page().body(60).box(360, 120, 520, 236).text('Figure 1: A plot', 380, 256);
  for (let base = 125; base < 240; base += 14) page.text('Text beside the plot, set to one width', 72, base, 340);
  page.text('here.', 72, 251);
  near(page.body(290).extent('figure', '1').area, [360, 120, 520, 259]);
});

test('every extent holds its caption and stays on the page, whatever is printed there', () => {
  let state = 9;
  const random = (most) => Math.floor(((state = (state * 48271) % 2147483647) / 2147483647) * most);
  for (let i = 0; i < 60; i++) {
    const page = new Page().body(60 + random(40), 2);
    let base = 140;
    for (let number = 1; base < 660; number++) {
      const kind = random(3);
      const left = 72 + random(200);
      if (random(3)) page.box(left, base, left + 40 + random(250), base + 20 + random(80));
      if (random(2)) cells(page, base + 10, 1 + random(5));
      if (kind < 2) page.text((kind ? 'Table ' : 'Figure ') + number + ': A title', left, base + 100 + random(20));
      else page.text('x = y', left, base + 110).text('(' + number + ')', 513, base + 110, 528);
      base += 125 + random(60);
      if (random(2)) page.body(base, 1);
      base += 20;
    }
    const targets = targetsOn(page.rows, WIDTH);
    for (const target of targets) {
      const { area, marked } = objectExtent(page.rows, page.grid, targets, target, WIDTH, HEIGHT);
      const place = 'seed 9, page ' + i + ', ' + target.kind + ' ' + target.printed;
      assert.ok(marked.length, place);
      if (!area) continue;
      assert.ok(area.left < area.right && area.top < area.bottom, place);
      assert.ok(area.left >= -1 && area.right <= WIDTH + 1 && area.top >= -1 && area.bottom <= HEIGHT + 1, place);
      for (const line of marked)
        assert.ok(line.left >= area.left - 1 && line.right <= area.right + 1 && line.top >= area.top - 1, place);
    }
  }
});

test('ink that touches is one part, and an area tells its ink and its blank stretches', () => {
  const grid = { width: 8, height: 5, cell: 2, dark: new Uint8Array(40) };
  for (const [x, y] of [
    [0, 0],
    [2, 0],
    [1, 1],
    [6, 3],
    [7, 3],
  ])
    grid.dark[8 * y + x] = 1;
  assert.deepEqual(drawnParts(grid), [
    { left: 0, top: 0, right: 6, bottom: 4 },
    { left: 12, top: 6, right: 16, bottom: 8 },
  ]);
  const all = { left: 0, top: 0, right: 16, bottom: 10 };
  assert.deepEqual(inkBands(grid, all), [
    { top: 0, bottom: 4 },
    { top: 6, bottom: 8 },
  ]);
  const cleared = withoutInk(grid, [{ left: 0, top: 0, right: 8, bottom: 4 }]);
  assert.deepEqual(inkWithin(cleared, all), { left: 12, top: 6, right: 16, bottom: 8 });
  assert.equal(inkWithin(cleared, { left: 0, top: 0, right: 8, bottom: 10 }), null);
  assert.equal(grid.dark[0], 1, 'the grid itself is kept');
});
