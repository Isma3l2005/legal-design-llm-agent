#!/usr/bin/env python3
"""Generalized Procédure-mode proof: any compliance question, one page out.

This is the script that answers "is the mode hardcoded to the MAR example":
it takes ANY question and ANY code filter, retrieves, generates, firewalls,
and renders. Nothing inside the pipeline is MAR-specific.

Usage:
    python scripts/proof_procedure.py \
        --question "Puis-je résoudre le contrat sans mise en demeure ?" \
        --code "Code civil" \
        --out outputs/proof_resolution.svg

    # Several codes:
    python scripts/proof_procedure.py --question "..." \
        --code "Code civil" --code "Code de commerce" --out outputs/x.svg

    # No filter (whole corpus):
    python scripts/proof_procedure.py --question "..." --out outputs/x.svg

Model: LDA_MODEL env var, default mistral. deepseek-v4-flash:0731-cloud
produces richer trees.
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ollama import Client as OllamaClient
from qdrant_client import QdrantClient

from phase1_pipeline import (
    OLLAMA_HOST,
    firewall,
    legal_design_generate,
    retrieve,
)
from svg_renderer import render_folio

QDRANT_PATH = os.environ.get(
    "QDRANT_PATH",
    str(Path(__file__).resolve().parent.parent / "qdrant_data"),
)


def run(question: str, codes=None, out_path=None, lawyer_focus: str = "") -> int:
    """Full chain: retrieve -> generate procedure -> firewall -> render SVG."""
    qd = QdrantClient(path=QDRANT_PATH)
    ollama = OllamaClient(host=OLLAMA_HOST)

    retrieved = retrieve(ollama, qd, question, top_k=12, filter_codes=codes)
    print(f"Retrieved {len(retrieved)} articles"
          + (f" (filter: {codes})" if codes else "") + ":")
    for r in retrieved:
        print(f"  {r['code']} Art. {r['article']}  (score {r['score']:.3f})")

    result = legal_design_generate(ollama, question, retrieved, mode="procedure",
                                   lawyer_focus=lawyer_focus)

    if result.get("grounded") is False:
        print("REFUSED by the coverage gate (empty retrieval): nothing to render.")
    else:
        result["retrieved_articles"] = retrieved
        cites = [
            c for node in result.get("nodes", [])
            for c in node.get("citations", [])
        ]
        valid, details = firewall(qd, cites, retrieved_articles=retrieved)
        result["firewall_valid"] = valid
        print(f"\nTree: {len(result.get('nodes', []))} nodes, "
              f"{len(result.get('edges', []))} edges")
        for n in result.get("nodes", []):
            if n.get("kind") == "outcome":
                refs = "; ".join(
                    f"{c.get('code')} art. {c.get('article')}"
                    for c in n.get("citations", [])
                )
                print(f"  outcome [{n.get('outcome')}]: {n.get('label')}"
                      f"  <- {refs or 'NO CITATION'}")
        for d in details:
            status = "OK " if d["valid"] else "FAIL"
            print(f"  firewall[{status}] {d['code']} art. {d['article']}: "
                  f"exists={d['exists']} retrieved={d['retrieved']} "
                  f"quote={d['quote_valid']}"
                  + (f"  ({d['quote_error']})" if d.get("quote_error") else ""))
        print(f"Firewall: {'VALID' if valid else 'INVALID'}")

    pages, dropped, mermaid_failed = render_folio(result)
    if out_path:
        out = Path(out_path)
    else:
        out = Path(__file__).resolve().parent.parent / "outputs" / "procedure_proof.svg"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(pages[0], encoding="utf-8")
    # Persist the generation JSON next to the SVG, so renderer fixes can be
    # replayed without a new LLM call (render_folio is deterministic).
    out.with_suffix(".json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{len(pages)} page(s) rendered -> {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--question", required=True, help="the compliance question")
    ap.add_argument("--code", action="append", dest="codes", default=None,
                    help="corpus code to restrict retrieval to (repeatable)")
    ap.add_argument("--out", default=None, help="output SVG path")
    ap.add_argument("--focus", default="",
                    help="lawyer steering consigne (same as the app field), "
                         "e.g. which regime to apply or exclude")
    args = ap.parse_args()
    return run(args.question, codes=args.codes, out_path=args.out,
               lawyer_focus=args.focus)


if __name__ == "__main__":
    sys.exit(main())
