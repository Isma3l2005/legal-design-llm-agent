"""
Standalone contract-generation runner — mirrors the Streamlit app's contract
branch exactly, saving every artifact for offline review:

    PDF → text extraction (the app's pypdf path)
        → process_legal_design_async (chunked map-reduce, RAG, schema v2)
        → firewall on claim-derived citations (the app's P0 branch)
        → render_folio (SVG pages)
        → folio.pdf (vector, via cairosvg — best effort)

Artifacts written to <outdir>:
    pipeline_result.json — full result: sections, claims, grounding summary,
                           firewall verdict, number_warnings
    folio_page_N.svg     — the rendered deliverable pages
    folio.pdf            — all pages in one PDF (best effort)
    manifest.json        — model, endpoint, timings, extraction stats

Usage:
    .venv/bin/python scripts/run_contract_review.py <pdf-path> <outdir>
"""
import asyncio
import io
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pypdf import PdfReader, PdfWriter
from phase1_pipeline import (
    process_legal_design_async, build_corpus, firewall,
    OLLAMA_HOST, MODEL, LLM_HOST, _llm_model, CHUNK_TOKENS, estimate_tokens,
)
from svg_renderer import render_folio
from ollama import Client as OllamaClient


def extract_text(pdf_path: Path) -> str:
    """The app's fallback extraction path (pypdf), verbatim semantics."""
    reader = PdfReader(str(pdf_path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def folio_to_pdf(svg_pages):
    """Same as app.py's folio_to_pdf: one vector PDF page per SVG."""
    import cairosvg
    writer = PdfWriter()
    for svg in svg_pages:
        pdf_bytes = cairosvg.svg2pdf(bytestring=svg.encode("utf-8"))
        writer.add_page(PdfReader(io.BytesIO(pdf_bytes)).pages[0])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _ensure_cairo_env() -> None:
    """macOS + Homebrew: libcairo lives in /opt/homebrew/lib, which Apple's
    dlopen search path ignores — cairosvg (vector PDF export) then fails
    with 'no library called cairo'. Re-exec this process with
    DYLD_FALLBACK_LIBRARY_PATH set so PDF export works out of the box."""
    import os
    if sys.platform != "darwin" or os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"):
        return
    for p in ("/opt/homebrew/lib", "/usr/local/lib"):
        if (Path(p) / "libcairo.2.dylib").exists():
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = p
            os.execv(sys.executable, [sys.executable] + sys.argv)
    # No brew cairo anywhere: continue; folio_to_pdf degrades gracefully.


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    _ensure_cairo_env()
    pdf_path, outdir = Path(sys.argv[1]), Path(sys.argv[2])
    outdir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    # ── 1. Extraction (the app's path) ────────────────────────────────────
    text = extract_text(pdf_path)
    placeholders = len(re.findall(r"\[[^\]\n]{1,40}\]", text))
    mojibake = len(re.findall(r" \? ", text))
    print(f"[extract] {len(text):,} chars | ~{estimate_tokens(text):,} tokens | "
          f"{placeholders} [PLACEHOLDER]s | {mojibake} ' ? ' mojibake")

    # ── 2. Generation (the app's contract branch) ─────────────────────────
    ollama = OllamaClient(host=OLLAMA_HOST)          # embeddings: local daemon
    qd = build_corpus()                               # the app's Qdrant store
    t_gen = time.time()
    result = asyncio.run(process_legal_design_async(
        ollama, qd, text, mode="contract",
    ))
    gen_secs = round(time.time() - t_gen, 1)

    # ── 3. Firewall on claim-derived citations (app.py's P0 branch) ───────
    fw_valid = None
    fw_details = []
    if result.get("grounded", True) and result.get("citations"):
        fw_valid, fw_details = firewall(
            qd, result["citations"],
            retrieved_articles=result.get("retrieved_articles", []),
        )
        result["firewall_valid"] = fw_valid
    print(f"[grounding] {json.dumps(result.get('grounding'), ensure_ascii=False)}")
    print(f"[firewall ] valid={fw_valid} over {len(result.get('citations', []))} citations")
    print(f"[numbers  ] {len(result.get('number_warnings') or [])} warning(s)")

    # ── 4. Render ─────────────────────────────────────────────────────────
    pages, dropped, mermaid_failed = render_folio(result)
    for i, svg in enumerate(pages, 1):
        (outdir / f"folio_page_{i}.svg").write_text(svg, encoding="utf-8")

    # ── 5. Artifacts ──────────────────────────────────────────────────────
    (outdir / "pipeline_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    pdf_ok = False
    try:
        (outdir / "folio.pdf").write_bytes(folio_to_pdf(pages))
        pdf_ok = True
    except Exception as e:
        print(f"[pdf] export unavailable: {type(e).__name__}: {e}")

    manifest = {
        "source_pdf": str(pdf_path),
        "model_config": MODEL,
        "model_called": _llm_model(),
        "llm_endpoint": LLM_HOST,
        "embed_endpoint": OLLAMA_HOST,
        "chars": len(text),
        "est_tokens": estimate_tokens(text),
        "chunk_tokens": CHUNK_TOKENS,
        "placeholders": placeholders,
        "mojibake_dashes": mojibake,
        "generation_seconds": gen_secs,
        "total_seconds": round(time.time() - t0, 1),
        "pages": len(pages),
        # render_folio's second return value is dropped VISUALS (sections
        # that no longer fit are listed on the folio footnote instead).
        "dropped_visuals": [v.get("type") if isinstance(v, dict) else v
                            for v in (dropped or [])],
        "mermaid_failed": mermaid_failed,
        "pdf_export": pdf_ok,
        "grounding": result.get("grounding"),
        "firewall_valid": fw_valid,
        "firewall_details": fw_details,
        "number_warnings": result.get("number_warnings"),
    }
    (outdir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] {len(pages)} page(s) -> {outdir} "
          f"({manifest['total_seconds']}s, pdf={'yes' if pdf_ok else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())