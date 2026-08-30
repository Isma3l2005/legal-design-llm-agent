"""Regression tests for the legal-basis / FR-chrome behaviors added this session.

Covers, without any LLM / Qdrant / network dependency:
  1. the obligation matrix renders French headers and never leaks raw keys
     ("obligor", "duty");
  2. a visuals page whose visual has an over-long "why" caption ends it with " …";
  3. _build_overview_page places the legal-basis strip (heading "Fondements
     juridiques ...") at the bottom of the overview page when room allows;
  4. end-to-end cascade: a full 2-page review + overview + visuals + 2
     retrieved_articles keeps "Fondements juridiques" on the deliverable and
     never exceeds the 5-page governor;
  5. when the packed last visuals page plus the strip would overflow the usable
     zone (USABLE = 862), the lowest-priority visual is popped into `dropped`
     and the strip still renders, with total pages <= 5.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import svg_renderer as S


# ── helpers ─────────────────────────────────────────────────────────────
def _table_visual(nrows, ncols, cell, priority):
    """A `table` visual whose cells wrap to 2 lines (tall rows), giving a
    large, deterministic block height. The caller picks nrows to size it."""
    return {
        "type": "table", "anchor": 1, "priority": priority,
        "spec": {
            "headers": [f"C{i}" for i in range(ncols)],
            # distinct rows: identical ones now collapse (P4b) and the block
            # would no longer be tall enough to exercise the trim cascade
            "rows": [[f"{r} {cell}"] * ncols for r in range(nrows)],
        },
    }


def _full_review_sections():
    """Five ~900-char sections (no key_points) that together fill both REVUE
    pages, so the legal-basis strip can never fit on a review page."""
    para = ("L'article 1101 du Code civil defint le contrat comme une convention "
            "par laquelle une ou plusieurs personnes s'obligent, envers une ou "
            "plusieurs autres, a donner, a faire ou a ne pas faire quelque chose. "
            "Cette definition, issue de la reforme de 2016, regit l'ensemble des "
            "operations contractuelles, qu'elles soient conclues entre particuliers "
            "ou entre professionnels, et quelle que soit la matiere consideree, "
            "qu'il s'agisse de la vente, du depot, du mandat, de la location ou "
            "de toute autre convention generatrice d'obligations. ")
    # ~9 paragraphs => ~900 chars of repeated text
    text = (para * 9)[:900]
    return [{"title": f"Section {i}", "text": text, "key_points": []}
            for i in range(1, 6)]


def _articles():
    return [
        {"code": "Code civil", "article": "1709",
         "text": "Le depot est un contrat reel par lequel une personne recoit "
                 "la chose dautrui, a la charge de la garder et de la restituer."},
        {"code": "Code civil", "article": "1710",
         "text": "Le mandat est un contrat par lequel une personne donne a une "
                 "autre le pouvoir de faire quelque chose pour le mandant."},
    ]


# ── 1. obligation matrix: FR headers, no raw keys ──────────────────────
def test_obligation_matrix_french_headers_no_raw_keys():
    spec = {"obligations": [
        {"obligor": "Le cédant", "obligee": "Le cessionnaire",
         "duty": "Payer le prix", "deadline": "J+30", "status": "pending"},
    ]}
    h, svg = S._dg_obligation_matrix(spec)
    assert h > 0
    for label in ("Débiteur", "Créancier", "Obligation", "Échéance", "État"):
        assert label in svg, f"missing French header: {label!r}"
    assert "obligor" not in svg, "raw key 'obligor' leaked into the diagram"
    assert "duty" not in svg, "raw key 'duty' leaked into the diagram"


# ── 2. over-long "why" caption ends with " …" ───────────────────────────
def test_long_why_caption_ellipsised():
    long_why = ("Ce diagramme illustre pourquoi cette clause doit etre portee a "
                "l'attention du client avant toute signature definitive, car elle "
                "engage le debiteur sur une periode longue et conditionne le reste "
                "de la negotiation commerciale entre les parties.")  # > 1 wrapped line
    result = {
        "mode": "contract", "title": "Contrat de bail commercial",
        "subtitle": "S", "summary": "Synthese.",
        "sections": [{"title": "A", "text": "x", "key_points": []}],
        "overview_flowchart": None,
        "visuals": [
            {"type": "checklist", "anchor": 1, "priority": 1, "why": long_why,
             "spec": {"items": [{"label": "Paiement du loyer", "checked": True}]}},
        ],
    }
    pages, _, _ = S.render_folio(result)
    joined = "".join(pages)
    assert " …" in joined, "over-long 'why' caption must end with ' …'"


# ── 3. _build_overview_page places the legal-basis strip ────────────────
def test_overview_page_places_reference_strip():
    ref_block = S._draw_reference_articles([{"code": "Code civil", "article": "1709",
                                            "text": "Le depot est un contrat reel..."}])
    spec = {
        "nodes": [
            {"id": "A", "label": "Signature", "role": "action"},
            {"id": "B", "label": "Clôture", "role": "outcome"},
        ],
        "edges": [{"from": "A", "to": "B"}],
    }
    svg, placed = S._build_overview_page(spec, 1, 1, ref_block=ref_block)
    assert placed is True, "strip should fit below the overview diagram"
    assert "Fondements juridiques" in svg


# ── 4. end-to-end cascade guarantee ─────────────────────────────────────
def test_legal_basis_present_and_page_governor_respected():
    result = {
        "mode": "contract",
        "title": "Contrat de cession de fonds de commerce",
        "subtitle": "S",
        "summary": "Analyse de la cession.",
        "sections": _full_review_sections(),
        "risk_chips": [],
        "overview_flowchart": {
            "nodes": [
                {"id": "A", "label": "Signature", "role": "action"},
                {"id": "B", "label": "Clôture", "role": "outcome"},
            ],
            "edges": [{"from": "A", "to": "B"}],
        },
        "visuals": [
            {"type": "checklist", "anchor": 1, "priority": 1, "why": "durees",
             "spec": {"items": [{"label": "Paiement", "checked": True}]}},
        ],
        "retrieved_articles": _articles(),
    }
    pages, _, _ = S.render_folio(result)
    joined = "".join(pages)
    assert "Fondements juridiques" in joined
    assert len(pages) <= S.CAPS["max_total_pages"], \
        f"governor cap violated: {len(pages)} > {S.CAPS['max_total_pages']}"


# ── 5. trimming: strip still appears, popped visual is dropped ──────────
def test_strip_trims_last_visual_page_and_reports_drop():
    # A = block 498 (10 tall rows), B = block 338 (6 tall rows); packed
    # together they sum to 836 <= USABLE(862), but with the strip (rh=76)
    # they would reach 912 > 862 — so the cascade must pop the lower-priority B.
    visual_a = _table_visual(10, 3, "cell " * 20, priority=1)
    visual_b = _table_visual(6, 3, "cell " * 20, priority=2)
    result = {
        "mode": "contract",
        "title": "Contrat de prestation de services",
        "subtitle": "S",
        "summary": "Synthese.",
        # fills review => strip cannot sit there (P4b note: the compacted
        # basis slot — B2 — made sections shorter; 8 sections now needed to
        # truly fill the review pages)
        "sections": _full_review_sections() + _full_review_sections()[:3],
        "overview_flowchart": None,
        "visuals": [visual_a, visual_b],
        "retrieved_articles": _articles(),
    }
    pages, dropped, _ = S.render_folio(result)
    joined = "".join(pages)
    # The strip still renders (on the trimmed visuals page)
    assert "Fondements juridiques" in joined
    # The lower-priority visual B (6 rows) was popped and reported
    assert any(_as_dict(d).get("spec", {}).get("rows") is not None
               and len(_as_dict(d)["spec"]["rows"]) == 6 for d in dropped), \
        "the trimmed visual must appear in the returned dropped list"
    assert len(pages) <= S.CAPS["max_total_pages"], \
        f"governor cap violated: {len(pages)} > {S.CAPS['max_total_pages']}"


def _as_dict(x):
    return x if isinstance(x, dict) else (x.model_dump() if hasattr(x, "model_dump") else dict(x))
