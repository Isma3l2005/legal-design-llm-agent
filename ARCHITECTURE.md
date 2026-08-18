# Legal Design Agent — Architecture

## Overview
Pipeline: **Pydantic/Instructor → Async Map-Reduce → Governor → SVG DOM**

## Stack

| Component | Tech | Purpose |
|---|---|---|
| LLM Parsing | `instructor` + `pydantic` | Guaranteed JSON validation at API boundary |
| LLM | Ollama (local `mistral`) | OpenAI-compatible endpoint at `http://localhost:11434/v1` |
| Retrieval | Qdrant (local file) + `nomic-embed-text` | RAG over legal corpus (~9,700 articles) |
| Orchestration | `asyncio` | Parallel chunk processing |
| Render | `svg_renderer.py` | Deterministic A4 folio, max 5 pages |

## Key files

- `legal_models.py` — Pydantic schemas: `ContractSynthesis`, `ChunkResult`, `ConceptExplanation`
- `phase1_pipeline.py` — Main pipeline: `process_legal_design_async()` (entry point)
- `svg_renderer.py` — A4 renderer: `render_folio()` (entry point)
- `app.py` — Streamlit UI (thin shell over pipeline)
- `evals/test_pipeline.py` — Pytest harness against golden dataset

## Data Flow

```
User text
   │
   ▼
chunk_document(text, max_chars=3500)   # semantic boundaries
   │
   ▼
asyncio.gather(
   [process_chunk(c) for c in chunks]   # parallel RAG + LLM
)
   │
   ▼
aggregate (dedupe risk_chips, merged sections)
   │
   ▼
synthesize_legal_design()              # final deliverable via instructor
   │
   ▼
ContractSynthesis (Pydantic-valid)     # impossible to be malformed
   │
   ▼
render_folio()                         # builds SVG pages with element lists
   │                                    # total pages computed FIRST
   │                                    # footnote_text passed as argument (no .replace)
   ▼
List[str]  (1–5 SVG pages)
```

## Guarantees

- **100% valid JSON**: `instructor` mode `JSON` + Pydantic validation, auto-retry on mismatch
- **Deterministic title**: extracted from document, enforced after LLM call
- **No SVG string hacking**: pages built as Python element lists, single `"".join()` at boundary
- **Governor**: `render_folio` caps at 5 pages; overflow is impossible
- **Scanned PDFs**: OCR fallback via `pdf2image` + `pytesseract` when detected

## Running Evals

```bash
pytest evals/ -v
```

Validates:
1. Title determinism
2. Required risk chips extracted (fuzzy match)
3. Forbidden hallucinations absent
4. Visual types match expected
5. Governor page cap ≤ 5

## Dependencies

Python ≥ 3.9. See `pyproject.toml`.

For PDF/OCR (optional):
```bash
brew install tesseract poppler
```
