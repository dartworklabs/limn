# README and repository images

The images of the README, the user guide and the GitHub repository page. The logo files are copies of the brand
source's exports, not drawn here; the screenshots are of Limn itself.

| File | What it is | Where it comes from |
| --- | --- | --- |
| `brand/wordmark-light.svg` | the wordmark "limn": ink strokes, vermilion pin, for light grounds | `site/figures/logo/wordmark-light.svg` |
| `brand/wordmark-dark.svg` | the same wordmark for dark grounds: cream strokes, the pin stays vermilion | `site/figures/logo/wordmark-dark.svg` |
| `app-light.png`, `app-dark.png` | the viewer, light and dark theme, on a sample paper with three pins (2880 x 1800); the READMEs and the guide don't show them | `site/figures/use/app-light.png`, `app-dark.png` |
| `social-preview.png` | the repository's social preview (1280 x 640): the wordmark on the paper ground with the tagline, set in Limn Sans | rendered with Playwright from `brand/wordmark-light.svg` |

The brand source is <https://github.com/dartworklabs/limn-sans>, branch `feat/export-figures`, commit
`0b76e883ffae42c508463cc8ff11309c3fd13986` (`make figures`; the manifest records `dirty: false`). The files here are
copied byte for byte; the SVGs and PNGs hash to:

```
4db19e9d17631a1a26f0d60e58c6e1401146d578b7eb2c7c7cd01bdeaa9beba4  brand/wordmark-light.svg
8c688f882ef38de41566e68c21e79c0d292ad82d6006d8362e06eed7771c596f  brand/wordmark-dark.svg
47818d97158bc5c454d4ed56a16d5b7001220b28da65849d820afc144b4ce934  app-light.png
72ffe49a8b1c87bc6629bbc5272114398add72a3fc8b1c5d24d8a474770caff6  app-dark.png
```

Colours: ink `#15161a`, paper `#fbfaf7`, cream `#f4ede1`, vermilion `#e8452c` (the pin only). Do not redraw or recolour the
wordmark; replace it with a fresh export. The screenshots show a sample paper ("Sample paper", "A. Author"), no real
manuscript. GitHub has no API for the social preview: upload `social-preview.png` under Settings, Social preview.

## User guide pictures

`walkthrough/` holds the pictures of the user guide ([`docs/README.md`](../README.md),
[`docs/README.ko.md`](../README.ko.md)) and of the root READMEs, one per interface language (`*.en.*`, `*.ko.*`) and
theme (`name.en.png`, `name.dark.en.png`). They are taken of Limn itself on invented papers
("A Short Walk to the Library", and in `viewer` "Shared Addresses for Manuscript Review"), with no real manuscript,
person, host or address. The screenshots are three times their displayed width, reduced to 256 colours:

| File | What it shows | Displayed width |
| --- | --- | --- |
| `step-1` to `step-4` | selecting, writing, saving and replying on a phone, on a Markdown document of one sentence | 376 |
| `terminal`, `pdf`, `pdf-pin`, `pdf-rebuild` | the first review of one's own manuscript: the address `limn serve` prints, the note box, the saved pin and **Rebuild PDF** | 376, `pdf-rebuild` 322 |
| `demo` | the sample that `limn demo` opens, with the pin its agent handled | 376 |
| `review` | the card of a pin awaiting review, with its changes | 322 |
| `access` | the owner's access list in **Settings** | 640 |
| `viewer` | the viewer with pins in every state, its six regions framed and numbered | 760 |
| `scene.*.gif` | the whole round, from the selection to **Confirm**, for GitHub, which plays no film from the repository | 880 |

Where one control matters, the rest of the picture is faded and the control has an ink frame. The numbers in `viewer`
are square ink badges so they do not read as the viewer's round, coloured pin marks; the list beside the image explains
them.

The site shows the same round as a film instead of the GIF: `docs/site/static/film/` holds a wide and a phone cut
(`film-desk`, `film-phone`) per language and theme as H.264 without sound, each with the frame shown before it plays.
The READMEs show the wide cut's frame in place of the GIF to a reader who asked for less motion.
`docs/site/film.json` says when each of the five captions' parts starts, and the film's length, in seconds. Change it
with the films.

Retake a picture when the screen it shows changes, in both languages and both themes. The guide build copies every
screenshot of the language, and `docs/site/test_search.py` checks that each one has its dark twin, loads and is
described.

The Limn logo and name are trademarks of Dartwork and are not covered by the software license
([TRADEMARKS.md](../../TRADEMARKS.md)). A fork must replace `brand/` and `social-preview.png` with its own.
