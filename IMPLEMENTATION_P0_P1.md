# P0 + P1 implementation log

*Implements UPGRADE_REPORT.md Parts 5 (P0, P1) and 3 (schema v2, grounding-by-
construction). Written 2026-08-28. All unit tests green (159), live golden evals
re-run against the real corpus — see `evals/baseline_report.json`.*

## What changed

### P0 — Stop the bleeding

| Item | Where | Notes |
|---|---|---|
| Firewall on contract mode | `app.py` (contract branch) + `legal_models.ContractSynthesis.citations` | The pipeline derives citations from **verified** claim/source/quote pairs; the app runs the existing 3-check firewall over them exactly like procedure mode. Verdict chip on the folio footnote + banner in the app. |
| Number/date diff (F6) | `grounding.check_numbers` | Amounts (€/EUR), percentages, durations, years and date-days in generated prose are diffed against the source contract (grouped forms, decimals, spelled-out numbers). Flag-don't-block: `number_warnings` on the result, warnings in the app, count in the folio footnote. |
| Retrieval top_k 3→5 + score log | `phase1_pipeline.retrieve` / `process_chunk` | Every `retrieve()` call appends ranked hits + dense scores to `outputs/retrieval_scores.jsonl` (rotates at 5 MB; `LDA_SCORE_LOG=0` disables). This is the τ-calibration data for the P2 score gate. |
| Hygiene (F9) | `phase1_pipeline.py` | `_CURRENT_LANG` module global deleted — the language is now computed once per document and passed as a parameter (the old global was a race under asyncio); `OUTPUT_CEILING`/`DENSITY` are model-coupled envs (`LDA_OUTPUT_CEILING`/`LDA_DENSITY`); the anti-Chinese prompt patches are replaced by `_LANG_DIRECTIVE` injection + a deterministic `validate_output_language` (CJK + stopword ratio, flag-don't-block); the silent `except: pass` on synthesis re-validation now logs. |

### P1 — Evidence-bound schema (schema v2)

- **`Claim` model** (`legal_models.py`): `text`, `sources` (span ids
  `[L1]..[Ln]`), `quote` (verbatim), `kind`. A claim stating a legal RULE
  (obligation/interdiction) **must** carry sources — the schema refuses an
  unsourced legal rule. Contract-fact claims (montant/duree/condition
  restating the contract's own terms) and judgment ("risque") may stay
  unsourced; they render visibly unverified.
- **Span-numbered context**: `grounding.numbered_context` renders retrieval
  as `[L1]..[Ln]` blocks (head + matched chunk, registry keeps full text).
  The contract single-shot prompt and the map-reduce synthesis (deduped top-10
  index) instruct the model to cite span ids and copy one sentence per claim.
- **Verification once, no loop**: `grounding.ground_claims` resolves every
  source id, verifies each quote (firewall check-3 semantics, extracted into
  `quote_in_text`), derives `{code, article, exact_quote_from_context}`
  citations from VERIFIED pairs only, and computes a folio grounding score.
  The app-level firewall then re-checks them against Qdrant (existence +
  retrieval + quote) with zero new logic.
- **Renderer**: per-section legal basis ("Fondement — Code civil · art.
  1709") from the articles each section's claims actually cite; unsupported/
  unsourced sections show a visible "Affirmations non vérifiées" mark; the
  folio footnote carries the firewall verdict + grounding score; flagged
  figures count. Legacy payloads (no claims) render unchanged.
- **HTML view**: per-claim rows with the verbatim quote, the article refs,
  and verified/unverified tags; grounding score on the review verdict;
  number warnings listed.
- **Output budget**: quote-bearing outputs ~2× prose volume; a reasoning
  model truncated at 16k mid-JSON (golden-set observed) and the salvaged
  output lost its sources. `max_tokens=24000` for procedure AND contract.
- **Citation normalizer**: prose locators ("7, paragraphe 1, point a)") now
  collapse to the corpus article ("7") — the model writes these; before the
  fix the firewall rejected genuinely grounded citations.

## Measured (live evals, gpt-oss:20b-cloud, real corpus)

- 5/5 contract golden cases + procedure case pass; 159 unit tests green.
- **Zero unsupported claims** across every case (no fabricated quote survived
  grounding); every source reference resolvable; derived citations pass the
  3-check firewall.
- Grounding scores are honestly low (0.0–0.31) — that is the RETRIEVAL
  measurement the report predicted: the corpus (Code civil + commerce + MAR)
  covers commercial contracts thinly. P2 (hybrid retrieval + rerank + score
  gate) is the lever; P3 (semantic gate + one bounded repair) targets the
  ≥95% faithfulness bar.
- The `scanned_01` case (765-char OCR avenant) yields 0 sourced claims and
  renders all-unverified marks — the system refusing to dress weak retrieval
  up as confident prose is the intended behavior.

## Known variance

- Live chip matching flakes by model (one run omitted "loyer" on a bail;
  passed on rerun — recorded in `baseline_report.json`).
- Live evals need an unlocked Qdrant store: `QDRANT_PATH` to a snapshot
  (`cp -R qdrant_data /tmp/... && rm -f .../.lock`).

## Deferred to P2/P3 (per the report)

Hybrid sparse+dense retrieval + rerank (τ from the score log now collecting),
clause-aware contract spans [C1..Cm] (which let contract-fact claims cite
their clause), regime detection, the semantic NLI gate + one bounded repair,
and the ~30-case labeled golden set.