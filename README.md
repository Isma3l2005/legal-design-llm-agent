# Legal Design agent

Turns French contracts into readable, designed folios. A local RAG pipeline
grounds every simplification in real articles, checks each citation against
the corpus before accepting it, and renders the result as a capped A4
document (SVG for PDF export, HTML for the browser). The corpus is French
law from Légifrance (Code civil, Code de commerce) plus the EU Market Abuse
Regulation and its implementing acts, pulled from EUR-Lex.

## Example output — a 7-page SPA, rendered

Real pipeline run on `tests/fixtures/mock_contrat_cession.pdf` (a 7-page
share-purchase agreement, blank template with 76 placeholders, printed
mojibake) — full artifacts in `docs/examples/review_cession_01/`:

<p align="center">
  <a href="docs/examples/review_cession_01/page_1.png"><img src="docs/examples/review_cession_01/page_1.png" width="58%" alt="folio p1 — résumé, vigilance chips, sections"></a>
</p>
<p align="center">
  <a href="docs/examples/review_cession_01/page_2.png"><img src="docs/examples/review_cession_01/page_2.png" width="48%" alt="folio p2 — sections"></a>
  <a href="docs/examples/review_cession_01/page_3.png"><img src="docs/examples/review_cession_01/page_3.png" width="48%" alt="folio p3 — sections"></a>
</p>
<p align="center">
  <a href="docs/examples/review_cession_01/page_4.png"><img src="docs/examples/review_cession_01/page_4.png" width="48%" alt="folio p4 — clickable overview map"></a>
  <a href="docs/examples/review_cession_01/page_5.png"><img src="docs/examples/review_cession_01/page_5.png" width="48%" alt="folio p5 — annexes visuelles"></a>
</p>
<p align="center">
  📄 <a href="docs/examples/review_cession_01/folio_cession_titres.pdf">folio_cession_titres.pdf</a> — les 5 pages A4 en vectoriel
</p>

What the folio guarantees, by construction: every citation quote is verified
verbatim against the retrieved article (entailment gate — a claim whose
quote fails is rebound to the span that actually verifies, or declassified
to an honest "non vérifié"), figures absent from the source contract are
flagged (the fabricated waterfall was omitted), and the client-facing pages
carry justified, naturally-flowed typography with a clickable overview map
(each box links to its folio section). On this blank template the folio
leads with the honesty warning: *MODÈLE NON REMPLI — 76 champs à compléter,
document non signable en l'état*.

## Quickstart

```bash
python3 -m venv .venv          # Python 3.10+
source .venv/bin/activate
pip install -e ".[dev,ocr]"

ollama pull mistral            # LLM (or set LDA_MODEL to another tag)
ollama pull nomic-embed-text   # embeddings

streamlit run app.py
```

First run embeds 9,776 articles (9,721 French + 55 EU) into `qdrant_data/`,
which takes a few minutes. Later runs load from disk in seconds.

## Layout

- `app.py`: Streamlit UI, the entry point.
- `phase1_pipeline.py`: chunk, retrieve, generate, firewall, synthesize.
- `legal_models.py`: pydantic schemas for the structured output.
- `svg_renderer.py`: deterministic A4 renderer, 5 pages maximum.
- `html_renderer.py` / `html_diagrams.py`: HTML export of the same result.
- `scripts/`: corpus builders (Legifrance, EUR-Lex, embeddings) and live-verification probes (PISTE, OpenLegi).
- `scripts/proof_mar_procedure.py`: end-to-end proof of the Procédure mode, writes `outputs/mar_procedure_proof.svg`.
- `scripts/proof_procedure.py`: the same proof for ANY question/code filter (the anti-hardcoding check); writes the SVG plus the generation JSON next to it.
- `scripts/replay_render.py`: re-renders a deliverable from that JSON, so a renderer fix never needs a new LLM call.
- `tests/`: unit and regression suite. `tests/fixtures/`: sample contracts.
- `evals/`: golden dataset and baseline report. Run with `pytest evals/ -v`.
- `docs/`: architecture diagrams, API reference material, background reading.
- `data/`: the local legal corpus. `qdrant_data/` holds the vector store and
  is not committed.

## EU corpus and builders

The corpus is 9,776 articles: 9,721 French (Code civil, Code de commerce)
plus 55 EU records from the Market Abuse Regulation (MAR) and its
implementing acts. EU records carry `jurisdiction: "EU"` and the canonical
regulation label as their `code`.

`scripts/fetch_eurlex_corpus.py` pulls the EU acts from EUR-Lex through
CELLAR. Discovery and download both go through the CELLAR SPARQL endpoint:
resolve the newest consolidated CELEX, then its French XHTML manifestation,
then GET that URL with `Accept: application/xhtml+xml`. Direct
`eur-lex.europa.eu/legal-content/...` links 302-bounce automated clients,
so CELLAR is the only path. The fetcher strips consolidation markers, cuts
annexes, maps "Article premier" to 1, and keeps the longest body per article
number.

```bash
python3 scripts/fetch_eurlex_corpus.py --instrument MAR,R2016/1055,R2016/522
python3 scripts/fetch_eurlex_corpus.py --all
```

`scripts/build_embeddings.py` is the offline builder for both Qdrant
collections. It honors `QDRANT_PATH`, so you can build into a shadow
directory while the app holds the main store lock:

```bash
QDRANT_PATH=qdrant_data_build python3 scripts/build_embeddings.py
# close the app, then swap the directories
```

Flags: `--force` rebuilds from scratch, `--chunks-only` / `--articles-only`
rebuild one collection, `--no-cache` bypasses the embedding cache. Close the
Streamlit app before building into the main store: Qdrant local mode holds an
exclusive lock, and deleting a live lock can corrupt the store. An interrupted
build resumes from `data/processed_corpus/embed_cache.jsonl`.

Retrieval uses a chunked index. Long articles are split into 900-character
windows with 120 characters of overlap, so a sub-provision (like the MAR
Art 17 deferral conditions at paragraph 3) is retrievable. Retrieval queries
the chunks, keeps the best score per article, and hydrates the full article
text from the one-point-per-article collection.

## Coverage gate

If retrieval finds nothing, `legal_design_generate` returns a refusal instead
of generating from the model's memory. The renderer draws a refusal page. In
law, an empty retrieval presented as a confident answer is worse than an
error. The chunked contract path refuses too when no chunk matched any
article. Known limit: the gate triggers on empty retrieval only, with no score
threshold yet.

## Grounded-by-construction contract mode

Contract analysis is evidence-bound (UPGRADE_REPORT P0/P1): the retrieved
articles are presented to the generator as numbered spans `[L1]..[Ln]`, and
the output schema (`legal_models.py`) requires every claim stating a legal
effect (obligation, interdiction, duree, montant, condition) to carry span
ids plus one verbatim quote. `grounding.py` verifies each quote against the
cited article (core-substring, firewall semantics), derives firewall
citations from the verified pairs only, and computes a folio grounding score.
Grounding exists by construction, not as a post-hoc hope.

Consequences:

- Contract folios carry the same firewall verdict as procedure mode (footnote
  on the deliverable, banner in the app): citations must exist in the corpus,
  have been retrieved, and quote it verbatim.
- Each section renders its own legal basis ("Fondement — Code civil · art.
  1709") from the articles its claims actually cite, replacing the blanket
  pass-through of the retrieval set. Unverified claims show a visible
  "Affirmations non vérifiées" mark — the refusal-page instinct extended to
  claim level.
- A deterministic number/date diff flags factual figures in the prose that
  the source contract does not contain (flag, don't block).
- An output-language validator (CJK characters + stopword ratio) replaces the
  anti-Chinese prompt patches.
- Every `retrieve()` call logs its ranked hits and dense scores to
  `outputs/retrieval_scores.jsonl` (`LDA_SCORE_LOG=0` to disable) — the τ
  calibration data for a future retrieval score gate. Contract chunks
  retrieve top-5 (was top-3).
- Output-budget constants are model-coupled envs now: `LDA_OUTPUT_CEILING` /
  `LDA_DENSITY`.

`grounding.py` holds the deterministic layer (span numbering, quote
verification, claim grounding, number diff, language validation), unit-tested
offline in `tests/test_grounding.py`.

## Procedure mode

A fourth mode ("Procédure" pill next to Contrat, Concept, Audit) turns a
compliance question into a one-page decision tree. Questions branch Oui/Non;
outcomes are typed prohibition, obligation, right, or no_obligation and are
color-coded. Every outcome cites its article, and the renderer puts a
per-outcome citation block under the tree plus a firewall verdict chip on the
page. The tree is firewalled like the other modes: citations must exist in the
corpus and quote it verbatim.

The first use case is the MAR inside-information disclosure tree. For
example, is there an obligation to publish inside information immediately
(MAR Art 17), can you defer (Art 17(4) plus the RTS 2016/1055 conditions),
and is disclosure prohibited when the information is already covered by a
confidentiality instruction.

## Design and current status

See `ARCHITECTURE.md` for the pipeline design and what it enforces. The
golden evals (`evals/baseline_report.json`) are green, 7/7 as of 2026-08-20.

```bash
pytest tests/ -q     # unit suite, 83 green
```
