# Folio v3: one designed opening per contract

Date: 2026-11-15. Builds on `docs/FOLIO-REDESIGN.md` and `docs/FOLIO-V2.md`.
Scope: the contract folio produced by Contrat mode, its page sequence and its
deterministic SVG renderer. Layout selection remains automatic.

## Why v3

V2 fixed type size and built three general visual systems. The three live
contract runs still opened like reports: the software and data-processing pages
showed an empty `La vie du contrat` label, the agency timeline used only the
left third of the page, and a table with no rows got a full page. The same runs
also showed `4 heures` instead of 24 hours, `non-concurrence` where the source
only had confidentiality, and `30 %` labelled as an amount.

V3 treats the opening page as a scenario page. The scenario is selected from
the analysis and the contract text, not from a template name.

## Layout map

`folio_editorial.LAYOUT_MAP_VERSION = "2026-11-16.1"`.

| Signal | Layout | Used when |
|---|---|---|
| `conditional_outcomes` | `decision` | a sale is subject to a condition |
| `retention_requirements` | `requirements` | cumulative safeguards plus retention and end-of-storage choices |
| `delivery_acceptance` | `delivery` | prerequisites, acceptance, correction loop |
| `approval_handoff` | `handoff` | agent order approval and handoff to the principal |
| `parallel_requirements` | `requirements` | four parallel guarantees without the storage path |
| `indefinite_life` | `timeline` | agency fallback when the approval path cannot be grounded |
| `independent_remedies` | `table` | compact source-linked answer table |

The selector reads the title, the claim text and the claim quotes. It does not
read the fixture filename. Scenarios are built in `folio_scenarios.py`.

## Page 1 designs

### Data processing

The page is the visual benchmark:

- four safeguards in a 2x2 grid, one outline icon per card and one clause pill
  per card;
- a dark retention strip with the exact phrase `Pendant le contrat, puis 3 ans
  après sa fin effective`;
- three end-of-storage choices in one grouped band;
- an escalation path that ends in `Aucune opération par défaut`;
- incident and written-choice deadlines in a compact `Repères` row.

The four safeguards are not assumed. If the generated analysis collapses them
into one claim, `contract_coverage.py` restores each source sentence as a claim
before the scenario is built.

### Software deployment

The centrepiece is the delivery and acceptance lane:

- two prerequisite cards feed the start of the delivery delay;
- five numbered stations run from test version to go-live;
- blocking reserves branch to a correction card with a visible return loop;
- silence branches to a pending card that states `Pas de mise en production`;
- the 70 % balance is tied to effective go-live, with the 30 % deposit shown
  separately.

### Commercial agency

The centrepiece is the approval handoff:

- the exact boundary `40 000 € HT` is split into two zones;
- the warranty-change exception spans the full width and applies at any amount;
- the handoff chain shows the principal's written approval, the confirmation to
  the client and the copy sent back to the principal;
- the termination timeline is secondary and shows 60 days, restitution and the
  12-month confidentiality period. It never adds non-concurrence unless the
  source contains it.

## Pagination

`folio_pages.py` now plans pages from measured blocks:

- empty blocks are not added;
- the requirements table and the remedies table are blocks, so a short table
  flows into the next clause on the same page;
- clause sections are packed by measured height, not by a fixed six per page;
- verification counts and the source legend live on the detail pages, not on
  page 1 or the synthesis page;
- the glossary and colophon share the final detail page so a 44 pt block does
  not create an orphan page.

The three live contracts stay at five A4 pages. The sale fixture and the saved
agency fixture stay at five. The Article 9 fixture stays at four.

## Corrections and source states

`folio_editorial.py` fixes three data paths:

- `vingt-quatre heures` is read as `24 heures`. The older duration regex matched
  the `quatre` inside the compound and produced `4 heures`.
- amounts written with `€` are now read. The older money regex required a word
  boundary after the euro sign and failed on `18 000 € HT`.
- `30 %` and `70 %` are labelled `Acompte` and `Solde` with `du prix` notes.

`contract_coverage.py` adds source sentences that a run may omit, including the
copy of the confirmation and the warranty-change exception. It is idempotent
and runs before layout.

## Verification

Measured on the exported PDFs:

- A4 MediaBox 595.5 x 842.25 pt.
- Five pages for the three live contracts and the sale fixture.
- Body text remains at 10.5 pt (12.75 pt word bbox in `pdftotext -bbox`).
- Charter and Helvetica Neue remain embedded through `rsvg-convert`.
- No page-1 opening question is truncated; long questions wrap to three lines.
- At 340 px wide thumbnails, each page-1 graphic is identifiable before any
  body text is read.

## Limits

- Coverage repair is sentence-level. It restores a known set of source patterns,
  not every clause a model might omit.
- Scenario pages require grounded structure. If the structure cannot be found,
  the page falls back to a compact source-linked table that still answers the
  question.
- The three contracts are synthetic. They test layout, grounding and reader
  tasks, not legal quality.
- The diagrams are deterministic SVG, not model output. The renderer still makes
  no model call.
