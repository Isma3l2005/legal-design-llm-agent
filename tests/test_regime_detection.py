"""
P2c — contract-regime detection + out-of-corpus containment.

The P4a contamination finding (lgf_cns_01): the real habitation lease got a
folio with 7 VERIFIED claims citing bail COMMERCIAL law ("durée minimale
neuf ans", art. L. 145-4) — correct quotes, wrong regime, stamped
"citations vérifiées". Detection is deterministic; containment restricts
retrieval to the droit commun (Code civil) for out-of-corpus regimes so no
specific wrong-regime article can reach the model.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase1_pipeline import detect_contract_regime, _regime_filter  # noqa: E402
from svg_renderer import render_folio  # noqa: E402


def _cases():
    import json
    path = ROOT / "evals" / "golden_dataset" / "dataset_v2.jsonl"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return {json.loads(l)["id"]: json.loads(l) for l in f if l.strip()}


def test_regime_detection_on_the_v2_matrix():
    cases = _cases()
    if not cases:
        return
    expected = {
        "fc_02": "cession_fonds", "fc_06": "cession_fonds",
        "tit_02": "cession_titres",
        "bail_02": "bail_commercial", "bail_06": "bail_commercial",
        "ctn_02": "cautionnement",
        "trv_01": "contrat_travail",
        "cns_01": "bail_habitation",
        "lgf_cns_01": "bail_habitation",  # the real Légifrance anchor
    }
    for cid, family in expected.items():
        case = cases.get(cid)
        if not case:
            continue
        rg = detect_contract_regime(case["input_text"])
        assert rg and rg["family"] == family, \
            f"{cid}: detected {rg and rg['family']}, expected {family}"


def test_out_of_corpus_regimes_restrict_to_droit_commun():
    """Habitation (loi 1989) and travail (Code du travail) are absent from
    the corpus: retrieval must be restricted to the Code civil and a
    regime-gap warning must ride the result."""
    for family, warn in (("bail_habitation", True), ("contrat_travail", True),
                         ("bail_commercial", False), ("cession_fonds", False),
                         ("cautionnement", False)):
        rg = {"family": family, "regime": "test", "corpus_complete": not warn,
              "restrict_codes": ["Code civil"] if warn else None, "score": 5}
        eff, gap = _regime_filter(rg, None)
        if warn:
            assert eff == ["Code civil"], f"{family}: restriction missing"
            assert gap and gap["corpus_complete"] is False
        else:
            assert eff is None and gap is None, f"{family}: false restriction"


def test_user_filter_wins_over_regime_restriction():
    rg = {"family": "bail_habitation", "regime": "x",
          "corpus_complete": False, "restrict_codes": ["Code civil"],
          "score": 9}
    eff, gap = _regime_filter(rg, ["Code de commerce"])
    assert eff == ["Code de commerce"], "user's manual filter must win"


def test_regime_gap_renders_on_the_folio():
    """The regime warning must LEAD the footnote and force the warning
    state — the client must see that the specific regime was not covered
    BEFORE reading any verdict."""
    result = {
        "mode": "contract", "title": "CONTRAT DE LOCATION D'UN LOGEMENT NU",
        "subtitle": "S", "summary": "Un bail d'habitation.",
        "sections": [{"title": "Durée", "text": "Durée de trois ans.",
                      "key_points": [], "claims": []}],
        "risk_chips": [], "overview_flowchart": None, "visuals": [],
        "regime_gap": {"family": "bail_habitation",
                       "regime": "Bail d'habitation (loi n° 89-462)",
                       "corpus_complete": False},
        "firewall_valid": True,
        "grounding": {"claims_total": 2, "claims_supported": 1,
                      "claims_unsupported": 0, "claims_unsourced": 1,
                      "score": 0.5},
    }
    pages, _, _ = render_folio(result)
    joined = " ".join(pages)
    assert "régime applicable non couvert" in joined.lower(), \
        "regime warning missing from the folio"
    assert "89-462" in joined, "the detected regime must be named"
    # warning leads: it appears before the verdict chip text
    wi = joined.lower().find("régime applicable non couvert")
    vi = joined.lower().find("citations vérifiées")
    assert vi == -1 or wi < vi, "regime warning must precede the verdict"


def test_no_regime_gap_no_warning():
    """In-corpus contracts must not carry the regime warning."""
    result = {
        "mode": "contract", "title": "CONTRAT DE BAIL COMMERCIAL",
        "subtitle": "S", "summary": "Un bail commercial.",
        "sections": [{"title": "Durée", "text": "Durée de neuf ans.",
                      "key_points": [], "claims": []}],
        "risk_chips": [], "overview_flowchart": None, "visuals": [],
        "firewall_valid": True,
        "grounding": {"claims_total": 2, "claims_supported": 2,
                      "claims_unsupported": 0, "claims_unsourced": 0,
                      "score": 1.0},
    }
    pages, _, _ = render_folio(result)
    assert "non couvert" not in " ".join(pages).lower()