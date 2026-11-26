# Folio integrity: binding, qualifiers and geometry

Date: 2026-11-15. Scope: the failures seen in the three recent Contrat folios,
why they entered, and the checks that now catch them on new contracts.

## Root causes

### Wrong data-processing excerpts

`_requirements_table_block` built two "Extraits du contrat" cards from
`brief._sections[0]` and `brief._sections[-1]`. It concatenated every claim quote
in those sections. For the data contract that selected the object clause for
"Garanties" and the follow-up clause for "Alternatives".

The analysis had the right safeguard claims. The presentation model chose the
wrong sections and joined quotes without a separator.

The block now prints the exact quote attached to each requirement and each
alternative. Each row carries its own clause pill, state and quote. There is no
section-level excerpt card left to mis-select.

### Software folio used "mandant"

Two presentation constants named the principal:

- `_EFFECT_TEMPLATES["confidentialite"]`
- the `_GLOSSARY` entry for confidentiality

Both are now party-neutral. A contract binding step extracts the roles in the
current contract and rejects a model summary or claim that introduces a role
from another contract family. The software folio now says only Client and
Prestataire.

### Agency cover dropped `ouvrés` and `encaissé`

`_DUR` and `_DEADLINE_COUNT` captured `jours` but not the qualifier that
followed it. `10 jours ouvrés` became `10 jours` before the timeline was built.
`build_facts` wrote `du montant HT` for the commission and ignored
`effectivement encaissé`.

The extraction patterns now carry the qualifier on the `Value`. The commission
note keeps `effectivement encaissé`, and the timeline keeps `15 jours
calendaires` or `10 jours ouvrés` as written in the source.

## Commission is a rule, not a label

The old row builder rendered every commission claim with the fixed effect
"Commission sur les commandes acceptées". In the exhibition contract the quote
says "sommes hors taxes effectivement encaissées", so page 1 and page 2
published the opposite trigger. `_commission_effect` now reads the rate and
base from the quote, and commission, remise, casse and remboursement are
separate row families. `tests/test_commission_rules.py` asserts that the
exported pages agree and that the agency contract keeps its order base.

## Binding model

`contract_binding.py` parses article headings from `_contract_text` and exposes:

- `parse_clauses`, `extract_parties`;
- `bind_claim`, which checks clause identity, exact quote presence, caption
  support, party roles, numeric consistency and required qualifiers;
- `valid_excerpt_for`, which returns an excerpt only when the quote is bound to
  the item's clause.

States are `ok`, `unchecked` when no source text is available, `external_law`
for a statute quote, `wrong_clause`,
`quote_not_found`, `unsupported_caption`, `foreign_party`, `contradictory`,
`missing_qualifier`, `missing_quote` and `clause_not_found`.

`compile_brief` annotates every claim, filters unstable claims out of facts,
rows and scenarios, and records the unresolved issues on the `Brief`. Detail
pages show `Extrait non lié` when a section still contains an unbound claim.

Material facts use one `Value` shape across the opening page, summary cards,
diagrams and detail pages. It carries actor, action, trigger, value, unit,
qualifier, exception, source reference, quote and state. The requirement and
step models carry the same quote and state fields.

## Geometry

`graph_checks.check_geometry` parses the rendered SVG and checks:

- text against text, ignoring adjacent lines of the same block;
- text against source pills;
- connector paths against text and pills;
- text outside the content width and text entering the footer.

Connector paths are marked `class="connector"` by `_path`. The checks caught
three real failures during this iteration:

- the software branch connector crossing the `Réponse du Client` label;
- the retention pill touching the retention headline;
- a long fact note running into the source column or the right margin.

`folio_layout.measure_lines` is now used for cards, value cells and long excerpts
so the row height is based on the measured line count rather than a fixed guess.

## Regressions

`tests/test_contract_integrity.py` covers:

- item-bound data excerpts and exact clause containment;
- no `mandant` in the software folio;
- `10 jours ouvrés` and `effectivement encaissé` in the agency folio;
- a valid quote attached to the wrong clause being rejected;
- a foreign party in a model summary being omitted;
- party-name replacement;
- changed amounts and deadline units;
- long labels and section titles without geometry errors;
- a contradictory value being omitted;
- synthetic connector, pill, deadline and clipping geometry failures;
- the normal `render_folio` entry point exporting a QA PDF.

## Limits

- Binding needs `_contract_text`. Saved analyses without it remain
  `unchecked` rather than being marked wrong.
- A model can return one quote covering several obligations. Facts and timeline
  steps now select the sentence that matches the claim text, but a clause that
  encodes two facts in one sentence still needs a human-readable split.
- Support scoring is lexical. It catches a quote from an unrelated clause and a
  quote that shares no content words with the caption, but it is not an
  entailment model.
- Geometry checks use measured text widths with the same font model as the
  renderer. Glyph fallback in the PDF exporter can still differ by a fraction.
- The tests are synthetic contracts. They prove the gates fire, not legal
  correctness.

## Verification run

The three source contracts were run through the normal Contrat path with
`scripts/qa_contract_fixtures.py`, which calls `process_legal_design_async`,
`render_folio` and `write_folio`.

```bash
QDRANT_PATH=/tmp/ld-qdrant .venv/bin/python scripts/qa_contract_fixtures.py \
  --outdir /tmp/contract_qa
```

All three exported five-page A4 PDFs. Their page 1s used the delivery,
retention and handoff scenarios, not the fallback table. The QA results are
also rendered under `outputs/integrity_fix/qa_latest_*`.

The saved live regressions are rendered under `outputs/integrity_fix/` without
touching the earlier `outputs/folio_final/` PDFs.

## Second QA pass

Current suite: 57 tests. `pytest tests -q` passes and `ruff check .` is clean.

The rendered QA pass surfaced five page-level issues that the first checks did
not name:

- The software acceptance card used the Cl. 5 go-live sentence and rewrote
  `procès-verbal favorable` as `sans réserve`. The card now selects the Cl. 4
  acceptance claim and keeps the source phrase.
- The data safeguard cards used short canonical labels. They now derive their
  detail from the same sub-span as the quote, including paper-record access
  limits and the duty to record anomalies and follow-up.
- The data table called the decision-maker `Responsable`. It now uses the role
  found in the choice quote, so the data contract says `Client`.
- The agency timeline cut `sauf date ultérieure convenue par écrit`. The full
  cessation detail is retained and wraps within the timeline slot.
- `VISUAL SECONDAIRE` was removed. The approval diagram now has two route cards
  that converge on the same `Confirmation` and `Copie au Mandant` boxes.

Table and map cells now carry `data-cell-x0` and `data-cell-x1` bounds.
`check_geometry` reports `geometry.cell_overflow` when text leaves its own cell
or crosses the reserved gap before the next column. The software map deadline is
checked in this way and now wraps to two lines inside its value cell.

Generalization variants are generated by `scripts/qa_contract_variants.py`:
renamed parties, reversed clause order, long titles, changed amounts and
deadline units. All three variants export five pages with zero geometry errors.
