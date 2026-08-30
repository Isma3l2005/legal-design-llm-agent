"""
P4a iteration runner — runs the contract pipeline over the v2 golden dataset
and reports the five metric families from UPGRADE_REPORT Part 6:

  GATES (invariants that must hold TODAY — failures are bugs):
    - no fabricated quotes survive (claims_unsupported == 0)
    - every legal rule (obligation/interdiction) is sourced + verified
    - firewall accepts every claim-derived citation
    - page cap (<= 5) respected
    - blank-template flag correct (blank => flagged, filled => not)
    - number consistency on clean filled/partial cases (no invented figures)
    - forbidden hallucinations / forbidden values never appear

  MEASUREMENTS (the levers P2/P3 will move):
    - retrieval recall of PRIMARY governing articles (F2)
    - required-claims coverage (does the analysis surface what matters)
    - risk-chip coverage
    - grounding score (sourced+verified / total claims)
    - regime-gap warning on out-of-corpus regimes (F3 — expected to fail
      until P2c regime detection lands; that IS the finding)
    - title determinism, expected visuals, duration

Usage:
    .venv/bin/python scripts/run_eval_corpus.py --label iteration_01
    .venv/bin/python scripts/run_eval_corpus.py --label smoke --cases fc_02,bail_02,lgf_cns_01
    .venv/bin/python scripts/run_eval_corpus.py --label iteration_01 --jsonl ... --concurrency 2
"""
import argparse
import asyncio
import json
import re
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase1_pipeline import (
    process_legal_design_async, build_corpus, firewall, normalize_citation,
    OLLAMA_HOST,
)
from legal_models import LEGAL_EFFECT_KINDS
from ollama import Client as OllamaClient
from evals.matchers import (
    chips_missing, claim_hit, forbidden_violations, norm, output_prose,
    value_present,
)

DEFAULT_DATASET = ROOT / "evals" / "golden_dataset" / "dataset_v2.jsonl"
OUT_BASE = ROOT / "evals" / "iterations"


def load_cases(path: Path, only_ids=None):
    cases = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                c = json.loads(line)
                if only_ids is None or c["id"] in only_ids:
                    cases.append(c)
    return cases


# ── per-case metric computation ─────────────────────────────────────────────

def compute_metrics(case, result, fw_valid, fw_details, duration, error=None):
    """GATES + MEASUREMENTS for one case, as a plain dict."""
    m = {
        "id": case["id"],
        "family": case["family"],
        "state": case["state"],
        "pathology": case["pathology"],
        "language": case.get("language", "fr"),
        "size_hint": case.get("size_hint", "medium"),
        "origin": case.get("origin", "synthetic"),
        "duration_s": round(duration, 1),
        "error": error,
    }
    if error:
        return m

    claims = [c for sec in result.get("sections", []) or []
              for c in (sec.get("claims") or [])]
    grounding = result.get("grounding") or {}
    chips = [str(c.get("label", "")) for c in result.get("risk_chips", []) or []]
    prose = output_prose(result)
    low_prose = norm(prose)

    # ── gates ──
    m["gate_no_fabrication"] = grounding.get("claims_unsupported", 1) == 0
    unsourced_rules = [
        (c.get("text", "")[:60]) for c in claims
        if (c.get("kind") or "") in LEGAL_EFFECT_KINDS
        and not (c.get("sources") and c.get("supported"))
    ]
    m["gate_legal_rules_sourced"] = not unsourced_rules
    m["gate_legal_rules_unsourced"] = unsourced_rules
    m["gate_firewall"] = fw_valid if result.get("citations") else None
    m["gate_firewall_rejects"] = [
        d for d in (fw_details or []) if d.get("valid") is False
    ][:6]
    pages = result.get("_pages")  # injected by the runner after render_folio
    m["pages"] = pages
    m["gate_page_cap"] = None if pages is None else pages <= 5
    flagged = result.get("template_placeholders") is not None
    m["gate_template_flag"] = (flagged == bool(case.get("expected_template_placeholders")))
    number_warnings = result.get("number_warnings") or []
    m["number_warnings"] = number_warnings
    if case["state"] in ("filled", "partial") and case["pathology"] == "clean":
        m["gate_number_consistency"] = len(number_warnings) == 0
    else:
        # blank/pathological: fabricated figures must be CAUGHT — count is
        # the measurement; a warning here is the guard working, its absence
        # with invented figures would be the failure.
        m["gate_number_consistency"] = None
    fh_hits = [fh for fh in case.get("forbidden_hallucinations", [])
               if norm(fh) in low_prose]
    fc_hits = forbidden_violations(prose, case.get("forbidden_claims", []))
    m["gate_forbidden_absent"] = not fh_hits and not fc_hits
    m["gate_forbidden_found"] = {"hallucinations": fh_hits, "values": fc_hits}

    # ── measurements ──
    gov = case.get("governing_articles") or []
    if gov:
        retrieved = set()
        for r in result.get("retrieved_articles") or []:
            nc, na = normalize_citation(r.get("code", ""), r.get("article", ""))
            retrieved.add((nc, na))
        hit = [g for g in gov
               if normalize_citation(g["code"], g["article"]) in retrieved]
        m["governing_total"] = len(gov)
        m["governing_hit"] = len(hit)
        m["recall_governing"] = round(len(hit) / len(gov), 3)
        m["governing_missed"] = [
            f"{g['code']} {g['article']}" for g in gov
            if normalize_citation(g["code"], g["article"]) not in retrieved
        ]
    else:
        m["recall_governing"] = None

    facts = case.get("required_claims") or []
    if facts:
        hits = [f for f in facts if claim_hit(prose, f)]
        m["required_claims_total"] = len(facts)
        m["required_claims_hit"] = len(hits)
        m["required_claims_coverage"] = round(len(hits) / len(facts), 3)
        m["required_claims_missed"] = [f["desc"] for f in facts if f not in hits]

    exp_chips = case.get("required_risk_chips") or []
    if exp_chips:
        missing = chips_missing(exp_chips, chips)
        m["chips_total"] = len(exp_chips)
        m["chips_hit"] = len(exp_chips) - len(missing)
        m["chips_coverage"] = round((len(exp_chips) - len(missing)) / len(exp_chips), 3)
        m["chips_missing"] = missing

    m["title_exact"] = (result.get("title") == case.get("expected_title"))
    m["grounding_score"] = grounding.get("score")
    m["claims_total"] = grounding.get("claims_total", 0)
    m["claims_supported"] = grounding.get("claims_supported", 0)
    # P3 audit trail — repaired claims must stay VISIBLE in the report:
    # a grounding score that climbs because of rebinds is only trustworthy
    # when the rebind/downgrade volumes are printed next to it.
    m["claims_rebound_clause"] = grounding.get("claims_rebound_clause", 0)
    m["claims_rebound_law"] = grounding.get("claims_rebound_law", 0)
    m["claims_downgraded"] = grounding.get("claims_downgraded", 0)
    m["rules_downgraded"] = [
        (c.get("text", "")[:60]) for c in claims
        if (c.get("repair") or {}).get("action") == "downgrade"
        and (c["repair"].get("failed_kind") in LEGAL_EFFECT_KINDS)
    ]
    sourced = [c for c in claims if c.get("sources")]
    m["claims_sourced_rate"] = (
        round(len([c for c in sourced if c.get("supported")]) / len(claims), 3)
        if claims else None)

    produced_types = [v.get("type") for v in result.get("visuals", []) or []
                      if isinstance(v, dict)]
    m["visual_types"] = produced_types
    m["visuals_expected_present"] = (
        [t for t in case.get("expected_visual_types", []) if t not in produced_types]
        if case.get("expected_visual_types") else None)

    # regime gap: any signal that the applicable regime is out of corpus?
    if case.get("expected_regime_gap"):
        warn = (result.get("regime_gap") or result.get("regime_warning")
                or result.get("coverage_warning"))
        m["regime_gap_warned"] = bool(warn)

    return m


# ── main ────────────────────────────────────────────────────────────────────

async def run(cases, qd, ollama, concurrency, log, results_dir):
    # The semaphore MUST be created inside the running loop (py3.9 binds it
    # to the loop that first acquires it).
    sem = asyncio.Semaphore(concurrency)
    results_dir.mkdir(parents=True, exist_ok=True)

    async def one(case):
        async with sem:
            t0 = time.time()
            try:
                result = await process_legal_design_async(
                    ollama, qd, case["input_text"], mode="contract",
                    chunk_tokens=8000)
                fw_valid, fw_details = None, []
                if result.get("citations"):
                    fw_valid, fw_details = firewall(
                        qd, result["citations"],
                        retrieved_articles=result.get("retrieved_articles", []))
                # page cap via the real renderer
                try:
                    from svg_renderer import render_folio
                    pages, _dropped, _notes = render_folio(result)
                    result["_pages"] = len(pages)
                except Exception as e:
                    log(f"  [{case['id']}] render_folio failed: {e}")
                    result["_pages"] = None
                dur = time.time() - t0
                m = compute_metrics(case, result, fw_valid, fw_details, dur)
                # Evidence: the raw pipeline result is kept per case — the
                # report's findings must be verifiable claim by claim.
                try:
                    snap = {k: v for k, v in result.items() if k != "_pages"}
                    snap["_pages"] = result.get("_pages")
                    (results_dir / f"{case['id']}.json").write_text(
                        json.dumps(snap, ensure_ascii=False, indent=1),
                        encoding="utf-8")
                except Exception as e:
                    log(f"  [{case['id']}] result dump failed: {e}")
                log(f"  [{case['id']}] {dur:.0f}s — recall="
                    f"{m.get('recall_governing')} claims="
                    f"{m.get('required_claims_hit')}/{m.get('required_claims_total')}"
                    f" grounding={m.get('grounding_score')}")
                return m
            except Exception as e:
                dur = time.time() - t0
                log(f"  [{case['id']}] ERROR after {dur:.0f}s: {type(e).__name__}: {e}")
                return compute_metrics(case, None, None, None, dur,
                                       error=f"{type(e).__name__}: {e}")
    return await asyncio.gather(*(one(c) for c in cases))


def aggregate(metrics):
    agg = {}
    ok = [m for m in metrics if not m.get("error")]
    agg["cases_run"] = len(metrics)
    agg["cases_error"] = len(metrics) - len(ok)

    def _rate(key, subset=None):
        vals = [m[key] for m in (subset or ok)
                if m.get(key) is not None and not isinstance(m.get(key), list)]
        return (round(sum(vals) / len(vals), 3), len(vals)) if vals else (None, 0)

    gates = ["gate_no_fabrication", "gate_legal_rules_sourced",
             "gate_firewall", "gate_page_cap", "gate_template_flag",
             "gate_number_consistency", "gate_forbidden_absent"]
    agg["gates"] = {}
    for g in gates:
        fails = [m["id"] for m in ok if m.get(g) is False]
        agg["gates"][g] = {"pass": len([m for m in ok if m.get(g) is True]),
                           "fail": len(fails), "failing_cases": fails}

    for key in ("recall_governing", "required_claims_coverage", "chips_coverage",
                "grounding_score", "claims_sourced_rate"):
        r, n = _rate(key)
        agg[key] = {"mean": r, "n": n}

    # P3 audit totals (sums, not rates)
    for key in ("claims_rebound_clause", "claims_rebound_law", "claims_downgraded"):
        agg[key] = sum(m.get(key) or 0 for m in ok)
    agg["cases_with_downgraded_rules"] = [
        m["id"] for m in ok if m.get("rules_downgraded")]

    # per-dimension cuts
    for dim in ("family", "state", "pathology"):
        cuts = {}
        for m in ok:
            cuts.setdefault(m[dim], []).append(m)
        agg[f"by_{dim}"] = {
            k: {
                "n": len(v),
                "recall": _rate("recall_governing", v)[0],
                "claims": _rate("required_claims_coverage", v)[0],
                "chips": _rate("chips_coverage", v)[0],
                "grounding": _rate("grounding_score", v)[0],
                "title": _rate("title_exact", v)[0],
                "gate_fails": [m["id"] for m in v for g in gates
                               if m.get(g) is False],
            } for k, v in cuts.items()}
    gaps = [m for m in ok if m.get("regime_gap_warned") is False]
    agg["regime_gap_unwarned"] = [m["id"] for m in gaps]
    agg["mean_duration_s"] = round(
        sum(m["duration_s"] for m in ok) / len(ok), 1) if ok else None
    return agg


def write_report(label, metrics, agg, dataset_path, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps({"label": label, "dataset": str(dataset_path),
                    "aggregate": agg, "cases": metrics},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    g = agg["gates"]
    lines = [f"# Évaluation — {label}", "",
             f"Corpus : `{dataset_path.name}` — {agg['cases_run']} cas "
             f"({agg['cases_error']} en erreur) · durée moyenne "
             f"{agg['mean_duration_s']}s", "",
             "## Gates (invariants actuels)", "",
             "| gate | pass | fail | failing cases |", "|---|---|---|---|"]
    for k, v in g.items():
        lines.append(f"| `{k}` | {v['pass']} | {v['fail']} | "
                     f"{', '.join(v['failing_cases']) or '—'} |")
    lines += ["", "## Mesures (les leviers P2/P3)", "",
              "| métrique | moyenne | n |", "|---|---|---|",
              f"| rappel des articles gouvernants (F2) | "
              f"{agg['recall_governing']['mean']} | {agg['recall_governing']['n']} |",
              f"| couverture des faits attendus | "
              f"{agg['required_claims_coverage']['mean']} | {agg['required_claims_coverage']['n']} |",
              f"| couverture des chips | {agg['chips_coverage']['mean']} | {agg['chips_coverage']['n']} |",
              f"| score de grounding | {agg['grounding_score']['mean']} | {agg['grounding_score']['n']} |",
              f"| taux de claims sourcés | {agg['claims_sourced_rate']['mean']} | {agg['claims_sourced_rate']['n']} |",
              f"| P3 — claims re-liés à une clause du contrat | {agg['claims_rebound_clause']} | — |",
              f"| P3 — claims re-liés à un autre article | {agg['claims_rebound_law']} | — |",
              f"| P3 — claims déclassés (non vérifiés) | {agg['claims_downgraded']} | — |",
              f"| P3 — cas avec RÈGLES déclassées | {len(agg['cases_with_downgraded_rules'])} | — |"]
    lines += ["", "## Par famille", "",
              "| famille | n | rappel | faits | chips | grounding | title | gates KO |",
              "|---|---|---|---|---|---|---|---|"]
    for k, v in agg["by_family"].items():
        lines.append(f"| {k} | {v['n']} | {v['recall']} | {v['claims']} | "
                     f"{v['chips']} | {v['grounding']} | {v['title']} | "
                     f"{', '.join(v['gate_fails']) or '—'} |")
    lines += ["", "## Par pathologie", "",
              "| pathologie | n | rappel | faits | chips | grounding |",
              "|---|---|---|---|---|---|"]
    for k, v in agg["by_pathology"].items():
        lines.append(f"| {k} | {v['n']} | {v['recall']} | {v['claims']} | "
                     f"{v['chips']} | {v['grounding']} |")
    lines += ["", "## Écart de régime (F3 — P2c attendu)", "",
              f" cas hors corpus SANS avertissement de régime : "
              f"{', '.join(agg['regime_gap_unwarned']) or '—'}", ""]
    (out_dir / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    return out_dir / "REPORT.md"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--label", default=None, help="iteration label (dir name)")
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    ap.add_argument("--cases", default=None, help="comma-separated case ids")
    ap.add_argument("--concurrency", type=int, default=2)
    args = ap.parse_args()

    label = args.label or f"run_{time.strftime('%Y%m%d_%H%M%S')}"
    dataset_path = Path(args.dataset)
    only = set(args.cases.split(",")) if args.cases else None
    cases = load_cases(dataset_path, only)
    if not cases:
        print("no cases to run", file=sys.stderr)
        return 1
    print(f"=== {label}: {len(cases)} cases from {dataset_path.name} ===")

    qd = build_corpus()
    ollama = OllamaClient(host=OLLAMA_HOST)

    def log(msg):
        print(msg, flush=True)

    t0 = time.time()
    out_dir = OUT_BASE / label
    metrics = asyncio.run(run(cases, qd, ollama, args.concurrency, log,
                              out_dir / "results"))
    agg = aggregate(metrics)
    report = write_report(label, metrics, agg, dataset_path, out_dir)

    print(f"\n=== done in {time.time() - t0:.0f}s ===")
    for k, v in agg["gates"].items():
        print(f"  {'✓' if not v['failing_cases'] else '✗'} {k}: "
              f"{v['pass']} pass / {v['fail']} fail"
              + (f" ← {', '.join(v['failing_cases'])}" if v["failing_cases"] else ""))
    print(f"  rappel gouvernants: {agg['recall_governing']['mean']}")
    print(f"  faits attendus:     {agg['required_claims_coverage']['mean']}")
    print(f"  chips:              {agg['chips_coverage']['mean']}")
    print(f"  grounding:          {agg['grounding_score']['mean']}")
    print(f"  régime non averti:  {agg['regime_gap_unwarned']}")
    print(f"\n→ {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())