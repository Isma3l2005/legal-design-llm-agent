# WorldCC Contract Design Pattern Library, local archive

Extracted: 2026-11-15 from <https://contract-design.worldcc.foundation/library>.

This folder is a reference archive, not a product implementation. It contains
the library's guide pages, its ten pattern families, all twenty-seven patterns,
and every example image served on the pattern pages.

## Counts

| Section | Count |
|---|---:|
| Guide and context pages | 11 |
| Pattern families | 10 |
| Patterns | 27 |
| Example and overview images | 77 |
| Documented examples | 49 |
| Additional guide images | 4 |
| Pattern pages with at least one image | 27 |

## Start here

![One reference image per pattern](CONTACT-SHEET.png)

- [ANALYSIS-LATEX.md](ANALYSIS-LATEX.md): how to turn this library into a
  deterministic, professional LaTeX document system, with a package
  architecture, a reader-task selector, a determinism protocol and a roadmap.
- [pattern-matrix.csv](pattern-matrix.csv): one row per pattern with family,
  reader question, LaTeX mechanism, print status and priority.
- [catalog.json](catalog.json): machine-readable inventory, family membership,
  image URLs and source links.

## Folder map

```
worldcc-library/
  README.md
  ANALYSIS-LATEX.md
  pattern-matrix.csv
  catalog.json
  guide/           11 pages: introduction, usability, how to browse, how to use
  families/        10 folders, each with README.md
  patterns/        27 folders, each with README.md, images/ and metadata.json
```

Every pattern page has this shape:

```
patterns/flowchart/
  README.md       front matter, description, examples with captions, LaTeX hook
  images/         every example image, numbered in page order
  metadata.json   source URL, families, image map, source links
```

## Pattern families

Patterns belong to more than one family. The counts below are membership
counts, not exclusive categories.

| Family | Patterns | Members |
|---|---:|---|
| [Emphasis](families/emphasis/README.md) | 8 | Checkboxes, Companion icons, Exemplar, Highlights, Icon system, Prominent section start, Split declaration, User guide format |
| [Explainers](families/explainers/README.md) | 12 | Chronological order, Clause summaries, Comic contracts, Delivery diagram, Exemplar, Flowchart, Guidance notes, Swimlanes, Table, Time-series graph, Timeline, User guide format |
| [Layering](families/layering/README.md) | 8 | Accordion, Clause summaries, Exemplar, Guidance notes, Skimmable headings, Swimlanes, Term sheet, User guide format |
| [Layout](families/layout/README.md) | 8 | Accordion, Checkboxes, Clause summaries, Guidance notes, Prominent section start, Skimmable headings, Split declaration, Table |
| [Navigation](families/navigation/README.md) | 11 | Accordion, Business terms first, Chronological order, Companion icons, Contract document map, Highlights, Icon system, Prominent section start, Skimmable headings, Table of contents, User guide format |
| [Organizing](families/organizing/README.md) | 12 | Accordion, Business terms first, Chronological order, Contract document map, Guidance notes, Icon system, Prominent section start, Skimmable headings, Table, Term sheet, Table of contents, User guide format |
| [Reviewing](families/reviewing/README.md) | 7 | Chronological order, Prominent section start, Skimmable headings, Swimlanes, Term sheet, Timeline, Table of contents |
| [Summarizing](families/summarizing/README.md) | 7 | Clause summaries, Delivery diagram, Flowchart, Skimmable headings, Table, Term sheet, Table of contents |
| [Tone of voice](families/tone-of-voice/README.md) | 8 | FAQ-style headings, Business terms first, Comic contracts, Companion icons, Conversational style, Guidance notes, Levity, User guide format |
| [Visuals](families/visuals/README.md) | 13 | Checkboxes, Comic contracts, Companion icons, Contract document map, Delivery diagram, Exemplar, Flowchart, Highlights, Icon system, Swimlanes, Table, Time-series graph, Timeline |

## Patterns

| Pattern | Families | Reader question | LaTeX mechanism | Print | Priority |
|---|---|---|---|---|---|
| [Clause summaries](patterns/clause-summaries/README.md) | Explainers, Layering, Layout, Summarizing | What does this clause mean in plain language? | Margin note or summary box | native | P0 |
| [Contract document map](patterns/contract-doc-map/README.md) | Navigation, Organizing, Visuals | Where am I in the document? | TikZ matrix plus hyperlinks | native | P0 |
| [Highlights](patterns/highlights/README.md) | Emphasis, Navigation, Visuals | What must I not miss? | One accent rule or tinted box | native | P0 |
| [Prominent section start](patterns/prominent-section-start/README.md) | Emphasis, Layout, Navigation, Organizing, Reviewing | Where does a major part begin? | Section opener with number and rule | native | P0 |
| [Skimmable headings](patterns/skimmable-headings/README.md) | Layering, Layout, Navigation, Organizing, Reviewing, Summarizing | Can I scan to the right section? | Descriptive headings plus bookmarks | native | P0 |
| [Table](patterns/table/README.md) | Explainers, Layout, Organizing, Summarizing, Visuals | How do these items compare? | booktabs, tabularx, siunitx | native | P0 |
| [Timeline](patterns/timeline/README.md) | Explainers, Reviewing, Visuals | When is each event or deadline? | TikZ timeline at fixed scale | native | P0 |
| [Table of contents](patterns/toc/README.md) | Navigation, Organizing, Reviewing, Summarizing | What is in the document? | titletoc or tocloft plus hyperref | native | P0 |
| [Business terms first](patterns/business-first/README.md) | Navigation, Organizing, Tone of voice | What did we agree commercially? | Fixed section order in data | native | P1 |
| [Checkboxes](patterns/checkboxes/README.md) | Emphasis, Layout, Visuals | Which options are chosen? | enumitem square labels | native | P1 |
| [Chronological order](patterns/chronological-order/README.md) | Explainers, Navigation, Organizing, Reviewing | What happened, in what order? | Dated list or longtable | native | P1 |
| [Companion icons](patterns/companion-icons/README.md) | Emphasis, Navigation, Tone of voice, Visuals | Where is the clause I need? | Fixed SVG or PDF icon set | native | P1 |
| [Exemplar](patterns/exemplar/README.md) | Emphasis, Explainers, Layering, Visuals | What does a completed answer look like? | tcolorbox worked example | native | P1 |
| [FAQ-style headings](patterns/FAQ-headings/README.md) | Tone of voice | Does this answer my question? | Question headings plus bookmarks | native | P1 |
| [Flowchart](patterns/flowchart/README.md) | Explainers, Summarizing, Visuals | Which path applies here? | TikZ decision nodes, one trigger per edge | native | P1 |
| [Guidance notes](patterns/guidance-notes/README.md) | Explainers, Layering, Layout, Organizing, Tone of voice | What should I do next? | Margin note or callout with source | native | P1 |
| [Icon system](patterns/icon-system/README.md) | Emphasis, Navigation, Organizing, Visuals | Can I recognize concepts consistently? | One icon family, fixed stroke | native | P1 |
| [Split declaration](patterns/split-declaration/README.md) | Emphasis, Layout | Who declares what? | paracol or minipage columns | conditional | P1 |
| [Swimlanes](patterns/swimlanes/README.md) | Explainers, Layering, Reviewing, Visuals | Who is responsible for each step? | TikZ lanes with fixed widths | conditional | P1 |
| [Term sheet](patterns/termsheet/README.md) | Layering, Organizing, Reviewing, Summarizing | What are the key terms in one place? | longtable key-terms sheet | native | P1 |
| [Accordion](patterns/accordion/README.md) | Layering, Layout, Navigation, Organizing | What details are behind this clause? | ocgx2 layers, print fallback | conditional | P2 |
| [Comic contracts](patterns/comic-contracts/README.md) | Explainers, Tone of voice, Visuals | Who does what, in pictures? | Commissioned vector art plus alt text | conditional | P2 |
| [Conversational style](patterns/conversational-style/README.md) | Tone of voice | Who is speaking to me? | Style guide and controlled voice | native | P2 |
| [Delivery diagram](patterns/delivery-dia/README.md) | Explainers, Summarizing, Visuals | Who hands what to whom? | TikZ chain with fixed nodes | native | P2 |
| [Levity](patterns/levity/README.md) | Tone of voice | Is this document human? | Tone only, optional illustration | native | P2 |
| [Time-series graph](patterns/time-series-graph/README.md) | Explainers, Visuals | How does the value change over time? | pgfplots from fixed CSV | conditional | P2 |
| [User guide format](patterns/user-guide-format/README.md) | Emphasis, Explainers, Layering, Navigation, Organizing, Tone of voice | How do I use this contract end to end? | Guide class with layered sections | native | P2 |

## Guide pages

| Page | What it covers |
|---|---|
| [Explore the Library](guide/library/README.md) | The full pattern index |
| [Introduction](guide/intro/README.md) | Purpose and scope |
| [Why use this Library?](guide/usability/README.md) | Usability and understandability |
| [A design pattern approach](guide/design-patterns/README.md) | What a pattern is |
| [Get started](guide/how-to/README.md) | How to begin |
| [Browsing the Library](guide/browsing/README.md) | How the catalogue is organised |
| [Start from the contract users](guide/start-from-users/README.md) | The reader-first questions |
| [Using the patterns](guide/using-the-patterns/README.md) | How to combine patterns |
| [Pattern families in brief](guide/families-overview/README.md) | Family logic |
| [Who is this Library for?](guide/for-whom/README.md) | Audiences |
| [FAQ](guide/faq/README.md) | Common questions |

## How this archive was made

Page text was fetched through Ollama's cloud `web_fetch` API, using the key in
`.env` (`LDA_API_KEY` / `OLLAMA_API_KEY`). Image URLs and example captions were
read from the page HTML, because the text API does not return media. Images
were downloaded from the library's S3 bucket and validated as image files.

Reproduce:

```bash
set -a; . ./.env; set +a
export OLLAMA_API_KEY="$LDA_API_KEY"
python3 scripts/extract_worldcc_library.py
```

The extractor is `scripts/extract_worldcc_library.py`. It skips the
"Share an example" interface tile, clears stale images before each run, and
writes `catalog.json`.

## Caveats

- Captions and rights lines are parsed from HTML. They are faithful enough for
  reference, but a few long captions may carry an extra designer credit or a
  dropped sentence. Check the image's rights line before reuse.
- Images are the property of the credited authors. The library states example
  rights per image; several are Creative Commons BY-ND, several are used with
  permission. Do not republish them without checking.
- The archive covers the pattern library, not the site's community comments,
  submitted examples behind a login, or the full PDFs linked from some examples.
- Five patterns, Chronological order, Icon system, Prominent section start,
  Skimmable headings and Split declaration, have only a "Share an example"
  placeholder on the public page. The archive keeps their overview image and
  does not invent an example.
- Some other patterns have only one or two public examples. That is the
  source's coverage, not a missing extraction.

## Licensing

Library text and example rights are governed by the WorldCC Foundation terms
and the per-example rights lines. This local archive is for internal reference
and design analysis. The LaTeX system described in
[ANALYSIS-LATEX.md](ANALYSIS-LATEX.md) must use original layouts and original
or properly licensed artwork, not copies of the examples.
