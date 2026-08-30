"""Compare the eval iterations' aggregate reports (evolution table).

Usage:
    .venv/bin/python scripts/compare_iterations.py [iteration_01 iteration_02 ...]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "evals" / "iterations"

METRICS = [
    ("rappel des articles gouvernants", "recall_governing"),
    ("couverture des faits attendus", "required_claims_coverage"),
    ("couverture des chips", "chips_coverage"),
    ("score de grounding", "grounding_score"),
    ("taux de claims sourcés", "claims_sourced_rate"),
]
GATES = [
    ("pages ≤ 5", "gate_page_cap"),
    ("drapeau modèle non rempli", "gate_template_flag"),
    ("interdits absents", "gate_forbidden_absent"),
    ("zéro quote fabriquée", "gate_no_fabrication"),
    ("règles sourcées", "gate_legal_rules_sourced"),
    ("firewall", "gate_firewall"),
    ("cohérence des chiffres", "gate_number_consistency"),
]


def load(label):
    p = BASE / label / "results.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))["aggregate"]


def fmt(v):
    return "—" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))


def main():
    labels = sys.argv[1:] or sorted(
        d.name for d in BASE.iterdir()
        if d.is_dir() and (d / "results.json").exists()
        and d.name.startswith("iteration"))
    aggs = {l: load(l) for l in labels}
    aggs = {l: a for l, a in aggs.items() if a}
    if not aggs:
        print("no results.json found")
        return 1
    ls = list(aggs)

    print(f"### Évolution des métriques\n")
    print(f"| métrique | {' | '.join(ls)} |")
    print(f"|---|{'---|' * len(ls)}")
    for name, key in METRICS:
        row = [fmt(a.get(key, {}).get("mean") if isinstance(a.get(key), dict) else a.get(key))
               for a in aggs.values()]
        print(f"| {name} | {' | '.join(row)} |")

    print(f"\n### Évolution des gates (pass / total-évaluable)\n")
    print(f"| gate | {' | '.join(ls)} |")
    print(f"|---|{'---|' * len(ls)}")
    for name, key in GATES:
        row = []
        for a in aggs.values():
            g = a.get("gates", {}).get(key, {})
            row.append(f"{g.get('pass', 0)}/{g.get('pass', 0) + g.get('fail', 0)}")
        print(f"| {name} | {' | '.join(row)} |")

    for l, a in aggs.items():
        unw = a.get("regime_gap_unwarned") or []
        n = a.get("cases_run")
        print(f"\n{l}: {n} cas · régime non averti: {unw or '—'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())