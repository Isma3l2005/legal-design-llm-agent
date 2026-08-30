#!/usr/bin/env python3
"""End-to-end proof: the lawyer's MAR disclosure tree as a grounded livrable.

Thin wrapper around scripts/proof_procedure.py: the MAR question plus the EU
code filter, the way a lawyer uses the app's code selector for a MAR question.

Usage:
    python scripts/proof_mar_procedure.py
    LDA_MODEL=deepseek-v4-flash:0731-cloud python scripts/proof_mar_procedure.py

Output: outputs/mar_procedure_proof.svg
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase1_pipeline import load_corpus
from proof_procedure import run  # noqa: E402  (same scripts dir via sys.path)

QUESTION = (
    "Une société cotée apprend que des discussions de fusion sont en cours. "
    "L'information est couverte par une instruction de confidentialité interne. "
    "Doit-elle publier immédiatement cette information privilégiée, "
    "peut-elle en différer la publication, ou ne doit-elle rien publier ?"
)

OUT = Path(__file__).resolve().parent.parent / "outputs" / "mar_procedure_proof.svg"


if __name__ == "__main__":
    eu_codes = sorted({
        c["code"] for c in load_corpus() if c.get("jurisdiction") == "EU"
    })
    print(f"Code filter: {eu_codes}")
    sys.exit(run(QUESTION, codes=eu_codes, out_path=OUT))
