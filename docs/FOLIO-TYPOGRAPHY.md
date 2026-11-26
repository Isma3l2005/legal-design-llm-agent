# Folio typography and measured layout

Date: 2026-11-16. Scope: the A4 folio rendered by normal `Contrat` mode
(`render_folio` -> `folio_pages.render_folio_editorial`).

## Root causes found

### 1. The measuring model was not the exporting font

`svg_renderer._text_w` summed a hand-written per-character table
(`0.54 em` for lowercase, `0.30 em` for a space, `0.73 em` for uppercase).
The exporter embeds Charter and Helvetica Neue. Measured against those faces
at the same size, the table was:

| Face | Sample | Table width | Real width | Error |
|---|---|---:|---:|---:|
| Charter | long safeguard sentence | 783.4 | 662.9 | +18.2 % |
| Charter | retention sentence | 1132.6 | 970.2 | +16.7 % |
| Charter | body paragraph | 1194.8 | 1003.3 | +19.1 % |
| Helvetica Neue | card title | 138.5 | 129.5 | +7.0 % |
| Helvetica Neue | table label | 127.2 | 118.0 | +7.8 % |

Wrapping therefore happened roughly 17 % too early for prose. The line was
then either left visibly short and ragged, or (in the blocks that asked for
justification) stretched by `_draw_line`, which positioned every word itself.
The stretch factor changed with the number of words and the length of the
line, so the gaps were uneven from line to line. This is the mechanism behind
the uneven spacing. There was no `textLength` and no `lengthAdjust` in the
SVG; the distortion came from the width table plus manual word placement.

### 2. Font fallback was ambiguous

The old stacks were:

```
SANS  = "-apple-system, 'Helvetica Neue', 'Inter', 'Segoe UI', Arial, sans-serif"
SERIF = "'New York', 'Charter', Georgia, serif"
```

`-apple-system` is not resolvable by rsvg/fontconfig and `New York` is not the
face that was embedded. The PDF actually contained `Charter-Roman`,
`Charter-Bold`, `Charter-Italic` and `HelveticaNeue`. Measuring with one face
and exporting another is enough to break a line even with a good table.
`folio_typography` now asks fontconfig which file it would use, loads that
file with `fontTools`, and puts the resolved family first in the CSS stack.
On this machine: Charter and Helvetica Neue.

A second fallback source was the text itself: `procès‑verbal` used U+2011
(non-breaking hyphen), which Charter does not contain. Pango pulled a Courier
fallback for that glyph, so a single word was set in a third face. U+2010 and
U+2011 are now normalised to the ordinary hyphen, and a test checks that every
non-ASCII character in a rendered text node exists in the face that draws it.

### 3. Fixed line advances and fixed card heights

Several blocks used a fixed advance smaller than the type:

- requirement table detail: 9.45 pt text with 11 px advance;
- requirement table quote: 7.9 pt text with 8.4 px advance;
- section side notes: 8.8 pt text with 9.6 px advance;
- cards and table rows with fixed heights.

When the content grew, the quote touched the detail above it and the card
label could meet the card body. The layout did not know the measured line
count. Rows now grow from `wrap`/`measure_lines`; cards measure their label
and body before the row height is chosen.

### 4. French spacing was collapsed

`wrap` used `str.split()`, which treats every whitespace as breakable. The
text had ordinary spaces before `: ; ? ! » % €`, inside `40 000` and inside
`10 jours ouvrés`. A colon could start a line, and an amount or a legal
qualifier could be split across lines. `french_spacing` now inserts no-break
spaces; the wrapper keeps those chunks together and the renderer draws them
as ordinary spaces, so Charter's double-width NBSP glyph is never used. It
also adds a missing space before `%`, `€`, `:` and `?` when the source omitted
it (`8%`, `40 000€`), while leaving URLs and clock times such as `12:30`
untouched.

## Measured effect

On the data-processing folio, page 3, the body column is 339 pt wide:

| Measure | Before | After |
|---|---:|---:|
| median line width | 277.7 pt (82 %) | 324.0 pt (96 %) |
| widest line | 289.5 pt (85 %) | 334.5 pt (99 %) |

The old wrapper broke the line before it had used the column; the new one
fills it and leaves a natural ragged edge. In the requirement table the quote
advance was 8.4 SVG units for 10.5-unit type (0.80 em). It is now 14.3 units
(1.32 em), with a 5-unit gap between detail and quote. The delivery branch
connector now runs 20 units left of the step-3 label and below the pill row,
instead of 14 units beside it and through the label band.

## Shared type scale

Design units (the renderer multiplies by `1.5` to get SVG units; the PDF is
`0.75 pt` per SVG unit):

| Role | Design | A4 points | Used for |
|---|---:|---:|---|
| `micro` | 6.60 | 7.42 | secondary references, map annotations |
| `meta` | 7.20 | 8.10 | eyebrows, source pills, footnotes |
| `label` | 8.00 | 9.00 | decision labels, table headers |
| `body_sm` | 8.80 | 9.90 | dense table cells, diagram detail |
| `body` | 9.333 | 10.50 | body copy |
| `lead` | 10.50 | 11.81 | lead, card titles |
| `h3` | 12.00 | 13.50 | sub-heading |
| `h2` | 14.00 | 15.75 | section heading |
| `h1` | 16.00 | 18.00 | page title |
| `display` | 19.00 | 21.38 | opening title |
| `value` | 24.00 | 27.00 | key figure |

Every editorial size is snapped to this closed set, so a page cannot invent a
fifteenth size. Body is 10.5 pt; decision labels are 9-9.9 pt; only secondary
references use 7.4-8.1 pt.

## Grid and spacing

- A4 794 x 1123 user units, 64-unit side margin, 666-unit content width.
- 20-unit card gutter; 16-unit three-column gutter.
- Spacing tokens: 2, 4, 8, 16, 24, 32, 48, 64.
- Section gap (24 + 16) is larger than the heading-to-body gap.
- Source pills have a reserved column in tables and a reserved bottom row in
  cards. Connector paths are routed below the label and pill band.

## Measured layout rules

- `folio_typography.text_width` uses the actual font file, with the bold or
  italic face when the text asks for it.
- `folio_typography.wrap_text` wraps with those widths and treats NBSP chunks
  as unbreakable.
- `folio_pages.para` draws one `<text>` node per line. Prose is left-aligned;
  no per-word positioning, no letter-spacing.
- Cards, table rows, the retention band, the delivery branch and the handoff
  timeline all derive their height from measured lines. A long retention
  headline is fitted to two lines down to body size, so it cannot push the
  repères row into the footer; a long card label grows its row instead of
  truncating.
- A section body that would exceed a page is split on line boundaries; the
  continuation carries a `Suite ·` heading.
- Long headings shrink within the h2/h3 tokens and wrap to two lines; they
  are no longer cut by a character count, and headings do not hyphenate.

## Verification

- `tests/test_typography.py` covers font resolution, width accuracy, absence
  of manual spacing primitives, one node per line, French spacing, the closed
  type scale, long headings, long table cells, long sections and amounts that
  stay whole.
- `tests/test_contract_integrity.py` keeps the geometry gates for the three
  live runs, the saved fixtures and the four audited failures.
- `scripts/qa_typography.py` replays the saved runs, exports PDFs under
  `outputs/typography_qa/after/`, verifies fonts and A4 size, runs geometry
  checks on every page, and writes before/after crops under
  `outputs/typography_qa/after/crops/`.
- The exported PDFs contain `Charter-Roman`, `Charter-Bold`,
  `Charter-Italic` and `HelveticaNeue`; body bbox height is about 12.8 pt,
  consistent with 10.5 pt Charter.
- Measured word widths now agree with the PDF text boxes: `Sous-traitant`
  measures 78.79 SVG units against 78.51 in the PDF (+0.35 %), `applique`
  52.66 against 52.47 (+0.35 %). The old table was 18 % out on the same
  words.

## Limits

- The type scale is snapped, not fluid. A page that needs a tiny caption still
  uses `micro`; it cannot request 6.9 pt.
- Section splitting is line-based and can break a paragraph at a line, not at
  a semantic boundary.
- The map page is a secondary reference surface and still uses `micro`/`meta`
  for annotations. Its value cells grow, but the column count is fixed.
- PDF text extraction still contains Type 3 space glyphs from rsvg; the
  visible spaces come from the font's ordinary space. This does not affect
  layout.
