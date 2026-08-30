# Legal Design agent: architecture

## Overview

Contract text in, designed folio out. The pipeline retrieves articles from a
local corpus of French and EU law, asks the LLM for structured output
validated by pydantic (via instructor), and renders the validated result to
deterministic A4 pages.

## Stack

| Component | Tech | Purpose |
|---|---|---|
| Structured output | `instructor` + `pydantic` | Schema validation with automatic retry on parse failure |
| LLM | Ollama (default `mistral`, override with `LDA_MODEL`) | OpenAI-compatible endpoint at `http://localhost:11434/v1` |
| Retrieval | Qdrant (local file) + `nomic-embed-text` | RAG over 9,776 legal articles in two collections |
| Orchestration | `asyncio` | Chunks processed in parallel |
| Render | `svg_renderer.py` | A4 folio, capped at 5 pages |

## Key files

- `legal_models.py`: pydantic schemas (`ContractSynthesis`, `ChunkResult`, `ConceptExplanation`, `ProcedureAnalysis`)
- `phase1_pipeline.py`: pipeline, entry point `process_legal_design_async()`
- `svg_renderer.py`: A4 renderer, entry point `render_folio()`
- `html_renderer.py` / `html_diagrams.py`: HTML export of the same validated result
- `app.py`: Streamlit UI over the pipeline
- `scripts/build_embeddings.py`: offline builder for both collections
- `scripts/fetch_eurlex_corpus.py`: pulls EU acts into the corpus via CELLAR
- `evals/test_pipeline.py`: pytest harness against the golden dataset

## Data flow

```
User text
   │
   ▼
chunk_document(text, max_chars=3500)     # split on semantic boundaries
   │
   ▼
asyncio.gather(process_chunk(c) ...)     # parallel retrieve + generate
   │
   ▼
aggregate                                # dedupe risk chips, merge sections
   │
   ▼
synthesize_legal_design()                # final deliverable via instructor
   │
   ▼
ContractSynthesis                        # pydantic-validated before rendering
   │
   ▼
render_folio()                           # pages built as element lists; total
   │                                     # count computed first, so footnotes
   │                                     # never need string patching
   ▼
List[str]  (1 to 5 SVG pages)
```

## Two-collection retrieval

Retrieval keeps two Qdrant collections. `legal_corpus` holds one point per
article with the full text in the payload: it is the firewall's existence and
quote object. `legal_corpus_chunks` holds overlapping 900-character windows
(120 overlap) so long articles, like MAR Art 17 at about 12.5k characters,
are retrievable by their inner provisions.

The retrieval flow:

```
query vector
   │
   ▼
chunk index (legal_corpus_chunks)     # top_k*4 candidates
   │
   ▼
dedupe chunk hits                    # best score per article
   │
   ▼
hydrate full article text            # scroll legal_corpus by (code, article)
   │
   ▼
retrieved articles                    # full text (firewall object) + the
                                      # matched chunk (generation context)
```

The generator sees, per article: the head (about 700 chars, for framing) plus
the matched chunk's window when it sits beyond the head. Head-only clipping
hid deep provisions from the model: L442-1 point 5° at ~1,500 chars in, MAR
Art 17(4) at ~4k chars in. The firewall still checks quotes against the full
article text.

When the chunk index is absent, retrieval falls back to the article vectors
directly. `scripts/build_embeddings.py` builds both collections offline. It
honors `QDRANT_PATH`, so building into a shadow directory
(`QDRANT_PATH=qdrant_data_build`) works while the app holds the main store
lock; swap the directories once the app is closed. Close the app before
building into the main store, because Qdrant local mode holds an exclusive
lock. An interrupted build resumes from
`data/processed_corpus/embed_cache.jsonl` (sha1 of model + text).

## Coverage gate

The gate sits after retrieval and before generation. If retrieval returns
nothing, `legal_design_generate` returns a refusal result (`grounded: False`)
instead of generating from model memory, and the renderer draws a refusal
page. Chunk mode is exempt because one clause may match no article while
neighbouring clauses do. The chunked contract path applies the same gate
before synthesis: if no chunk matched any article, it refuses rather than
synthesize a confident folio from thin air. Known limit: the gate triggers on
empty retrieval only, with no score threshold yet.

## Procedure mode

A compliance question in, a one-page decision tree out. The data flow:

```
Procédure UI → retrieve top_k=12 (regime coverage needs the wide net)
  → LEGAL_DESIGN_PROCEDURE_PROMPT (coverage rule bounded to question-relevant
    regimes; neighbouring regimes that retrieval swept in go to notes, never
    to the tree)
  → ProcedureAnalysis (pydantic; node labels capped at 80 chars, question
    labels always keep their question mark)
  → firewall on outcome citations
  → _procedure_page, refusal page on empty retrieval
```

`ProcedureAnalysis` caps at 14 nodes, 26 edges, and 4 notes. A tree with no
outcome node, or where no outcome carries a citation, fails validation. The
firewall runs on the outcome citations, and the verdict lands on the page as a
chip. Questions are closed Oui/Non; outcomes are typed
prohibition, obligation, right, or no_obligation and are color-coded. The
first use case is the MAR inside-information disclosure tree.

## EU corpus ingestion

`scripts/fetch_eurlex_corpus.py` pulls the EU acts through CELLAR. Direct
EUR-Lex legal-content URLs 302-bounce automated clients, so CELLAR is the
only path. The chain:

```
CELLAR SPARQL endpoint
  → newest consolidated CELEX under each base (STR()-safe on typed literals)
  → French expression → xhtml manifestation
  → GET with Accept: application/xhtml+xml
```

The parser strips consolidation markers, cuts annexes, maps "Article premier"
to 1, and keeps the longest body per article number. Each record carries
`jurisdiction: "EU"` and the canonical regulation label as its `code`.
Instruments are referenced by shorthand (MAR, R2016/1055, R2016/522), and
`_CODE_ALIASES` in `phase1_pipeline.py` normalizes LLM citations such as
"MAR Art 17" to the canonical labels so the firewall's existence check
accepts them.

## What the design enforces

- Structured output: instructor JSON mode with pydantic validation. Malformed responses are retried, not shipped.
- Fixed title: extracted from the document and re-applied after the LLM call, so the model cannot rename the contract.
- Page cap: `render_folio` never emits more than 5 pages. What does not fit is dropped and footnoted.
- Single string boundary: SVG pages are assembled once via `"".join()`, never patched with `.replace()` afterwards.
- Scanned PDFs: OCR fallback via `pdf2image` + `pytesseract` when text extraction comes back empty.
- Page fill: underfilled pages redistribute space between blocks; small overview diagrams scale up and center instead of floating at the top.
- Legal basis: in contract mode this is now per-claim (schema v2): each section carries `claims` with span ids ([L1]..[Ln]) and one verbatim quote; `grounding.py` verifies the quotes against the cited articles, derives firewall citations from the verified pairs only, and computes a folio grounding score. The renderer shows the articles each section actually cites ("Fondement — Code civil · art. 1709") and marks unverified claims visibly; the corpus-wide strip remains as the retrieval record, cascading through the last review page, the overview page bottom, the last visuals page, finally a dedicated page.

## Evals

```bash
pytest evals/ -v
```

The evals open the same local Qdrant store as the app, so close the app first
or run them against a snapshot:

```bash
cp -R qdrant_data /tmp/qdrant_eval && rm -f /tmp/qdrant_eval/.lock
QDRANT_PATH=/tmp/qdrant_eval pytest evals/ -v
```

Checked against the golden dataset:

1. Title determinism
2. Required risk chips extracted (fuzzy match)
3. Forbidden hallucinations absent
4. Visual types match expectations
5. Page cap respected

Current baseline in `evals/baseline_report.json`: 7/7 as of 2026-08-20 with
the default local model. Earlier failures were split between matcher gaps
(reverse synonyms like "limitation de responsabilité") and prompt coverage;
both were fixed, the full progression is in the report.

## Running the app

```bash
streamlit run app.py
```

Requires Ollama with `mistral` and `nomic-embed-text` pulled.

## Dependencies

Python ≥ 3.10, see `pyproject.toml`. For scanned PDFs:

```bash
brew install tesseract poppler
```
