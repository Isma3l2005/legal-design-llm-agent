# From the WorldCC library to deterministic LaTeX documents

Status: analysis and architecture only. No LaTeX package is implemented in
this step.

The archive is in this folder. The machine-readable matrix is
[pattern-matrix.csv](pattern-matrix.csv), the inventory is
[catalog.json](catalog.json), and every pattern has a folder under
[patterns/](patterns/).

## 1. What the library actually gives us

The library is not a template gallery. It is a grammar of reader problems and
repeatable solutions:

- ten families describe the job to be done: emphasis, explainers, layering,
  layout, navigation, organizing, reviewing, summarizing, tone of voice,
  visuals;
- twenty-seven patterns describe a specific move, such as a clause summary, a
  flowchart, a term sheet, a table of contents, or a timeline;
- every pattern page states what it is, what problem it solves, when and where
  to use it, why it works, and shows public examples with credits;
- patterns are multi-family. A clause summary is simultaneously an explainer,
  a layering device, a layout choice and a summary. This is the key design
  fact: implement capabilities, not twenty-seven isolated components.

Two guide pages carry most of the method:

- **Start from the contract users** asks who reads, what they need to know,
  what they need to do, what mistakes they make, on what medium, under what
  time pressure.
- **Using the patterns** says explicitly: do not use every pattern, choose
  carefully, combine only what serves the communication goal.

That is the correct entry point for a deterministic system. The pattern is
selected by a reader task and a content shape, not by visual appetite.

## 2. The core move

The current folio already has the right spine: structured analysis, typed
values, evidence, a deterministic SVG renderer. LaTeX should not become a
second, hand-made document. It should be the print renderer of the same
validated data.

```
contract + corpus
      │
      ▼
structured content model  ── schema validation ── evidence check
      │
      ▼
pattern selector (reader task × content shape × output profile)
      │
      ▼
LaTeX design system: tokens + pattern packages + class
      │
      ▼
deterministic build (pinned TeX Live, fixed date, fixed assets)
      │
      ├── screen PDF: links, optional layers, colour
      ├── print PDF: A4, grayscale-safe, embedded fonts
      └── accessible PDF: tagged, alt text, reading order
```

No language model writes TeX. A model may propose claims, summaries or a
diagram structure, but those pass through the schema and the evidence gates
before the renderer sees them. TeX is generated only by deterministic code
from validated fields.

## 3. Content model

The content model is the contract between analysis and layout. It should be
small, typed and boring.

| Object | Required fields |
|---|---|
| Document | id, version, language, jurisdiction, date, status, title, parties |
| Chapter | id, number, title, question, summary |
| Section | id, number, title, question, summary, body, sources |
| Obligation | actor, action, object, condition, deadline, source |
| Condition | trigger, consequence, alternatives, source, resolved state |
| Value | kind (`amount`, `percent`, `ratio`, `duration`, `deadline`), value, unit, source |
| Event | date or relative position, label, effect, source, unresolved state |
| Evidence | kind (`contract`, `statute`, `doctrine`), reference, quote, verification state, URL |
| Judgment | text, rationale, reviewer, approval state |

Two rules matter more than the field names:

1. **No presentation in the data.** No colours, font sizes, LaTeX commands or
   page coordinates. The renderer owns those.
2. **No unresolved value silently becomes a value.** A missing deadline is a
   state, not an empty string. The timeline and the decision diagram must be
   able to print "date non fixée".

The schema should be JSON Schema or Pydantic, versioned, and validated before
rendering. A failed validation stops the build; it does not produce a
best-effort PDF.

## 4. LaTeX architecture

Seven packages, one class, one token file.

| Package | Owns | Patterns |
|---|---|---|
| `lds-tokens` | Type scale, colours, spacing, grid, icon sizes, source states | all |
| `lds-layer` | Summary and detail layers, callouts, examples, guidance, accordion fallback | Clause summaries, Guidance notes, Exemplar, Accordion, User guide |
| `lds-nav` | Contents, running heads, clause IDs, bookmarks, document map, question headings | TOC, Contract map, Skimmable headings, FAQ headings, Business terms first |
| `lds-emphasis` | One-accent rules, key boxes, checkboxes, icons, section openers, split declarations | Highlights, Checkboxes, Icons, Companion icons, Prominent section start, Split declaration |
| `lds-tables` | Comparison tables, key-terms sheets, long tables, units and number alignment | Table, Term sheet, Time-series table |
| `lds-visuals` | TikZ flowcharts, timelines, swimlanes, delivery chains, maps; pgfplots charts | Flowchart, Timeline, Swimlanes, Delivery diagram, Contract map, Time-series graph |
| `lds-sources` | Verified, cited-only and unresolved source marks; margin citations; source appendix | all evidence-bearing patterns |

`ldbrief.cls` sits above them and fixes the page, the heading hierarchy, the
running heads and the output profiles (screen, print, large print,
accessible). The packages must not load each other in a cycle. `lds-tokens` is
the only package every other package may depend on.

### Suggested engine

LuaLaTeX, because the system needs Unicode, French typography, fontspec, and a
single font pipeline for screen and print. Pin the TeX Live release and the
font files. Do not rely on whatever fonts happen to be installed on the
author's machine.

### Suggested building blocks

`geometry`, `fontspec`, `microtype`, `babel` (French) or `polyglossia`,
`titlesec` or the KOMA section commands, `titletoc` or `tocloft`, `fancyhdr`
or `scrlayer`, `tcolorbox`, `marginnote` or `sidenotes`, `enumitem`,
`booktabs`, `tabularx`, `longtable`, `xltabular`, `siunitx`, `tikz` with
`positioning`, `shapes.geometric`, `arrows.meta`, `calc`, `fit`, `pgfplots`,
`hyperref`, `bookmark`, `ocgx2` for screen layers, `svg` for the icon set,
and a current LaTeX with `\DocumentMetadata` and `tagpdf` for tagged PDF.

Avoid `adjustbox`, `resizebox`, `scalebox` and automatic fit. They hide
overflow and make the visual result depend on the content. A diagram that does
not fit should be redesigned or moved, not shrunk to 6 pt.

## 5. Determinism protocol

LaTeX is deterministic in the typesetting sense: the same engine, packages,
fonts, data and engine state produce the same layout. PDF bytes still vary with
timestamps, trailer IDs and engine metadata. Define a reproducible build, not a
mathematical guarantee.

Required controls:

1. **Pinned toolchain.** A container image or TeX Live installation with a
   recorded version and package set. `tlmgr` from a live mirror is not a pin.
2. **Pinned fonts.** Font files live in the repository with hashes. No system
   font lookup at build time.
3. **Fixed date.** The document date comes from metadata. Ban `\today`.
   Set `SOURCE_DATE_EPOCH` and `FORCE_SOURCE_DATE=1` for the build.
4. **Fixed inputs.** No network, no shell escape, no generated image from an
   external service during the build. All assets are local and hashed.
5. **Fixed layout.** Explicit column widths, explicit page breaks for critical
   spreads, fixed TikZ coordinates, fixed pgfplots limits. No `graphdrawing`,
   no spring layout, no random jitter, no auto-fit.
6. **Stable ordering.** The renderer iterates sorted, schema-defined keys, not
   dictionary order from a model.
7. **Two passes.** `latexmk` runs until contents, references and bookmarks are
   stable. A build that needs a third pass is a bug.
8. **Normalised PDF.** Run `qpdf --deterministic-id` or the engine equivalent,
   then compare the rendered pages, not only the bytes.
9. **Recorded provenance.** Put content hash, template version, pattern map
   version and build date in the PDF metadata and in a colophon.

A practical command, once the class exists:

```bash
TZ=UTC SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)" FORCE_SOURCE_DATE=1 \
latexmk -lualatex -interaction=nonstopmode -halt-on-error -file-line-error \
  -outdir=build document.tex
```

Then verify with `pdffonts`, `pdfinfo`, `qpdf --check`, `pdftotext` for key
strings, and `diff-pdf` against the approved render.

## 6. Page and type system

A4 portrait, one master grid, no per-page invention.

| Token | Decision |
|---|---|
| Page | A4, 20 to 24 mm margins, fixed text block |
| Grid | 12 columns for visuals, 4 columns for text and margin notes |
| Body | 10.5 pt, 15 to 15.5 pt leading, serif |
| Labels | 7 to 8.5 pt sans, uppercase only for short labels |
| Headings | 24 / 18 / 14 / 11.5 pt, sentence case |
| Captions | 8.5 pt, muted, with source line |
| Accent | one navy, one brick for risk, one green for positive, one ochre for conditional |
| Rules | hairline 0.4 to 0.8 pt, never decorative |
| Source marks | contract pill, verified statute pill, cited-only dashed pill |
| Print safety | every colour distinction also carried by a word or pattern |

French typography is not optional: `babel` French, non-breaking spaces before
`: ; ! ? %` and inside currency, real guillemets, hyphenation with
`microtype`, no orphan headings, no widows on signature blocks, and a fixed
hyphenation policy. Do not justify without hyphenation. The folio already
showed the river gaps that unjustified justification produces.

## 7. Pattern matrix

The full table is [pattern-matrix.csv](pattern-matrix.csv). The design reading:

### P0, the foundation

These carry most of the value and are print-native:

- **Clause summaries** (margin or summary box): the backbone of layering.
- **Table** (booktabs, typed columns): comparisons, amounts, conditions.
- **Table of contents** and **skimmable headings**: navigation generated from
  the same section data.
- **Contract document map**: a one-page visual index with links.
- **Highlights**: one accent per page, never six.
- **Prominent section start**: a stable chapter opener.
- **Timeline**: dates and durations, including unresolved dates.

If the system ships only these eight, it already reads as professional and
deterministic. Everything else is an amplifier.

### P1, the working set

- **Flowchart** for real decisions, one trigger per edge.
- **Term sheet** for key terms.
- **Guidance notes** for "what to do next".
- **Exemplar** for worked examples.
- **Checkboxes** for options and confirmations.
- **Companion icons** and **icon system** for recognition.
- **Split declaration** for two-party statements.
- **Swimlanes** for responsibility across roles.
- **Chronological order**, **business terms first**, **FAQ headings**.

### P2, use sparingly

- **Accordion** is a screen pattern. In print it becomes a summary plus
  appendix or an optional content layer. It must never hide legally operative
  text from the printed page.
- **Comic contracts** require commissioned art, an art director and a legal
  review. They are not generated from a template.
- **Time-series graph** needs real data and a defensible axis. It is not a
  decoration.
- **User guide format**, **conversational style**, **levity** and **delivery
  diagram** are strong but easy to overdo.

## 8. Reader-task selector

Do not start from the pattern. Start from the question the reader asks.

| Reader task | Primary pattern | Supporting patterns |
|---|---|---|
| Find the clause that governs a situation | Contract map, TOC | Skimmable headings, companion icons |
| Understand an obligation quickly | Clause summary | Highlights, guidance note |
| Check a deadline or sequence | Timeline | Chronological order, table |
| Decide whether an exception applies | Flowchart | Decision table, highlights |
| Compare offers, options or limits | Table | Term sheet, highlights |
| Know who does what | Swimlanes | Delivery diagram, table |
| Review completeness before signature | Flowchart, swimlanes | Term sheet, timeline, TOC |
| Onboard a new reader | User guide | FAQ headings, exemplar, icons |
| Confirm a choice or declaration | Checkboxes, split declaration | Guidance note |
| Track a value over time | Time-series graph | Table, timeline |

The selector belongs in code, versioned, with one primary pattern and at most
two supporting patterns per reader task. This is the same discipline as the
current folio layout map (`2026-11-15.2`), extended from four layouts to the
library's families.

## 9. Visual grammar

### Flowchart

One question per decision node. One trigger per edge, written on the edge, with
its own source. Outcomes are typed (sale, caducity, obligation, prohibition,
no obligation). Explicit TikZ coordinates or a deterministic layered layout.
No shared connector that changes the meaning of one branch. No graph drawing
library with a random seed.

### Timeline

A fixed axis, not a scaled-to-fit strip. Dates and durations are typed. A
missing date is a visible unresolved node, not an omitted event. The agency
contract showed the failure mode: an invented cessation date. The print
timeline must refuse to invent one.

### Swimlanes

One lane per role, fixed widths, hand-offs labelled. Landscape if necessary.
Do not shrink five lanes into a portrait column.

### Contract map

A node grid or a nested outline, one page, with page and clause links. It is a
navigation device, not a second table of contents with different labels. Both
must be generated from the same chapter map.

### Tables and term sheets

`booktabs`, no vertical rules, right-aligned numbers, units via `siunitx`,
repeated headers in `longtable`, no `\resizebox`. A term sheet is not a
contract; label its legal status on the page.

### Charts

`pgfplots`, fixed axis limits, explicit ticks, source and date under the
figure. A chart without a data source is an illustration, and must be labelled
as one.

### Icons

One icon family, one stroke weight, one corner language. Icons support labels;
they never replace them. Every icon needs alt text in the tagged PDF.

## 10. Evidence and trust

The library's patterns are about comprehension, but a legal document also
needs provenance. The LaTeX system should make evidence part of the layout
grammar:

- every claim carries a source object, not a footnote added later;
- contract excerpts and verified statute quotations have different marks and
  different words, not just different colours;
- unresolved values print as unresolved states;
- corrections are recorded in an appendix, not silently changed;
- the document map links to the clause, the source and the verification state;
- page footers say what was checked, not "verified" in general.

`lds-sources` should be a first-class package, not a helper inside another
package. This is the part the WorldCC library does not provide, and it is the
part that makes the output legally defensible.

## 11. Accessibility and print

Two output profiles from one source:

- **Screen PDF**: hyperlinks, bookmarks, optional content layers for accordion
  material, RGB colour, thumbnails.
- **Print PDF**: A4, embedded fonts, no interactive-only content, grayscale
  check, 300 dpi raster assets, vector diagrams, crop marks only if the printer
  asks.
- **Accessible PDF**: tagged, language set, alt text for every visual, table
  headers marked, reading order verified, contrast checked. Use
  `\DocumentMetadata{lang=fr,pdfstandard=ua-2,tagging=on}` with a current
  LaTeX, and verify with `verapdf` or the PDF Association checker.
- **Large print**: a second profile with 12 to 14 pt body and reflowed tables.
  Do not scale the A4 page; re-typeset it.

PDF/X and tagged PDF can conflict. Choose the profile per recipient and record
which one was produced.

## 12. Build and quality gates

| Gate | Check |
|---|---|
| Schema | Content validates; required evidence present |
| Sources | Every displayed value traces to a source object |
| Layout | Exit 0; no overfull box above 2 pt; no missing references |
| Type | All fonts embedded; body size as specified; no text below 8 pt except labels |
| Pages | A4; page count within budget; no orphan headings; no widows on signatures |
| Colour | Contrast checked; grayscale print checked |
| Links | Internal and external links resolve; bookmarks present |
| Accessibility | Tagged PDF; alt text; table headers; reading order |
| Determinism | Two builds from the same commit produce the same rendered pages |
| Visual | Approved render diffed against the previous approved render |

The build should fail closed. A missing source, an unresolved condition or an
overfull critical table stops the PDF. A polished but wrong document is worse
than a refused one.

## 13. Roadmap

### Phase 0, foundation (about a week)

- Tokens, page class, grid, type scale, colour semantics.
- The P0 print set: clause summary, table, TOC, skimmable headings,
  highlights, prominent section start, contract map, timeline.
- One contract rendered end to end from the existing structured payload.
- Measured PDF: body size, fonts, page box, overfull boxes.

### Phase 1, the working set (two to three weeks)

- Flowchart, timeline, term sheet, guidance notes, icons, checkboxes,
  split declaration.
- Source package and evidence states.
- Reader-task selector in code, versioned.
- Two contracts plus one procedure.

### Phase 2, the guide and the screen (two weeks)

- Contract map, swimlanes, delivery diagram, exemplar, FAQ headings.
- Screen profile with optional layers; accessible profile.
- Time-series chart only if real data exists.

### Phase 3, pilot

- A lawyer reviews five documents.
- Measure time to answer three reader tasks, correction time, page count,
  print legibility and build reproducibility.
- Only then consider comic contracts or a fully custom guide format.

## 14. Decisions to make

1. **Class base:** KOMA-Script or memoir. Pick one after a two-page prototype;
   do not mix their section systems.
2. **Body size:** 10.5 pt with 15.5 leading, or 11 pt with 16. The current
   folio measured 10.5 pt on A4. Keep one.
3. **Print profile:** plain PDF, PDF/X, or PDF/UA first. They are different
   products.
4. **Screen layers:** whether the accordion is worth `ocgx2` complexity, or a
   summary plus appendix is enough.
5. **Art:** whether comic contracts or custom illustrations are in scope at all.
6. **Pattern budget per page:** one primary and at most two supporting
   patterns, or the page becomes a sample book.

## 15. What not to do

- Do not port all twenty-seven patterns into macros in one pass.
- Do not let a model emit LaTeX.
- Do not use `\resizebox` or `adjustbox` to make a diagram fit.
- Do not use colour as the only carrier of meaning.
- Do not hide operative text behind an accordion in print.
- Do not use an auto-layout graph library and call it deterministic.
- Do not copy the example images; use them as evidence of a pattern, then draw
  original components.
- Do not add a pattern because it looks good. Add it because a reader task and
  a content shape require it.

## 16. Where to look in the archive

- Reader-first method: [start-from-users](guide/start-from-users/README.md)
- Combining patterns: [using-the-patterns](guide/using-the-patterns/README.md)
- Layering backbone: [layering](families/layering/README.md)
- Navigation system: [navigation](families/navigation/README.md)
- Summary and review: [summarizing](families/summarizing/README.md),
  [reviewing](families/reviewing/README.md)
- Deterministic visual references: [flowchart](patterns/flowchart/README.md),
  [timeline](patterns/timeline/README.md),
  [swimlanes](patterns/swimlanes/README.md),
  [contract map](patterns/contract-doc-map/README.md)
- Print-native emphasis: [clause summaries](patterns/clause-summaries/README.md),
  [table](patterns/table/README.md), [highlights](patterns/highlights/README.md),
  [term sheet](patterns/termsheet/README.md)

The archive is reference material. The design system must be original, traced
to these reader tasks, and licensed for the artwork it actually ships.
