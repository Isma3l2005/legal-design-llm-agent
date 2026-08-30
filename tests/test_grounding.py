"""Offline tests for the P0/P1 grounding layer (no LLM, no Qdrant, no network).

Covers:
  1. numbered_context: span ids, registry, head+chunk rendering;
  2. quote_in_text: verbatim (any length), fabricated, Trojan-Horse;
  3. ground_claims: supported / unsupported / unsourced, citation derivation,
     schema-field annotations (supported, cited);
  4. check_numbers: injected wrong figures flagged, source figures not;
  5. validate_output_language: CJK detection, wrong-language detection;
  6. schema: a legal-effect claim without sources must fail validation;
  7. renderer: per-section basis line, unverified mark, verdict footnote;
  8. derived citations satisfy the firewall's quote check offline.
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import grounding as G
from grounding import (
    numbered_context, quote_in_text, ground_claims, check_numbers,
    validate_output_language,
)
from legal_models import Claim
from phase1_pipeline import normalize_citation
from svg_renderer import render_folio, CAPS

ARTICLE = (
    "Le louage de choses est un contrat par lequel l'une des parties s'oblige "
    "à faire jouir l'autre d'une chose pendant un certain temps, et moyennant "
    "un certain prix que celle-ci s'oblige de lui payer."
)

SPANS = {
    "L1": {
        "code": "Code civil",
        "article": "1709",
        "text": ARTICLE,
        "score": 0.9,
    },
    "L2": {
        "code": "Code civil",
        "article": "1641",
        "text": "Le vendeur est tenu de la garantie à raison des défauts cachés "
                "de la chose vendue qui la rendent impropre à l'usage auquel "
                "on la destine.",
        "score": 0.8,
    },
}


def test_numbered_context_spans():
    retrieved = [
        {"code": "Code civil", "article": "1709", "text": ARTICLE, "score": 0.9},
        {"code": "Code de commerce", "article": "L145-1", "text": "x" * 2000,
         "chunk_text": "passage pertinent interne " * 30, "score": 0.42},
    ]
    ctx, spans = numbered_context(retrieved)
    assert "[L1] Code civil Art. 1709" in ctx
    assert "[L2] Code de commerce Art. L145-1" in ctx
    assert "passage pertinent" in ctx  # long article shows the matched chunk
    assert spans["L1"]["article"] == "1709"
    assert len(spans["L2"]["text"]) == 2000  # registry keeps the FULL text


def test_quote_in_text_verbatim_any_length():
    assert G.quote_in_text("s'oblige à faire jouir l'autre d'une chose", ARTICLE)
    assert G.quote_in_text(ARTICLE, ARTICLE)
    assert not G.quote_in_text(
        "Le preneur doit payer une indemnité forfaitaire de 100 000 €", ARTICLE)
    assert not G.quote_in_text("", ARTICLE)
    assert not G.quote_in_text("x", "")


def test_quote_in_text_rejects_trojan_horse():
    trojan = ("Le louage de choses est un contrat par lequel l'une des parties "
              "s'oblige à payer une amende de 10 000 euros par jour de retard")
    assert not G.quote_in_text(trojan, ARTICLE)


def test_ground_claims_supported_unsupported_unsourced():
    res = {"sections": [{"claims": [
        {"text": "Une partie s'oblige à faire jouir l'autre.",
         "sources": ["L1"], "kind": "obligation",
         "quote": "s'oblige à faire jouir l'autre d'une chose"},
        {"text": "Le bailleur garantit 999 000 EUR.",
         "sources": ["L1"], "kind": "montant",
         "quote": "indemnité forfaitaire de 999 000 euros"},
        {"text": "Clause jugée risquée.", "sources": [], "kind": "risque"},
    ]}]}
    summary = G.ground_claims(res, SPANS)
    assert summary["claims_total"] == 3
    assert summary["claims_supported"] == 1
    # P3: a sourced claim whose quote matches NOTHING is declassified
    # (downgrade), not left falsely-sourced — the unsupported bucket is
    # reserved by construction, the honest residual is claims_downgraded.
    assert summary["claims_unsupported"] == 0
    assert summary["claims_downgraded"] == 1
    # downgraded claims join the honestly-unsourced bucket (+ the risque)
    assert summary["claims_unsourced"] == 2
    claims = res["sections"][0]["claims"]
    assert claims[0]["supported"] is True
    assert claims[1]["supported"] is False
    assert claims[1]["sources"] == []
    assert (claims[1].get("repair") or {}).get("action") == "downgrade"
    assert claims[2]["supported"] is False
    assert res["citations"] == [{
        "code": "Code civil", "article": "1709",
        "exact_quote_from_context": "s'oblige à faire jouir l'autre d'une chose",
        "_span": "L1",
    }]
    assert claims[0]["cited"] == ["Code civil · art. 1709"]


def test_poisoned_context_derives_no_citations():
    """Claims citing an irrelevant article must produce no citations."""
    res = {"sections": [{"claims": [
        {"text": "Le preneur paie le loyer le 5 du mois.",
         "sources": ["L1"], "kind": "obligation",
         "quote": "Le loyer est payable le cinq de chaque mois."},
    ]}], "citations": []}
    poisoned = {"L1": {"code": "Code civil", "article": "1",
                       "text": "Les lois entrent en vigueur à la date qu'elles fixent.",
                       "score": 0.1}}
    summary = G.ground_claims(res, poisoned)
    assert res["citations"] == []
    assert res["sections"][0]["claims"][0]["supported"] is False
    assert summary["score"] == 0.0


def test_check_numbers_flags_injected_spares_source():
    src = ("Le contrat prevoit une penalite de 100 000 EUR payable dans les "
           "trente (30) jours.")
    bad = {"summary": "", "sections": [{"text": "L'indemnité forfaitaire est de "
           "999 000 EUR, payable dans les 60 jours.", "key_points": [],
           "claims": []}], "risk_chips": []}
    flagged = {w["value"] for w in G.check_numbers(src, bad)}
    assert flagged == {"999000", "60"}
    good = {"summary": "", "sections": [{"text": "L'indemnité est de 100 000 EUR, "
            "payable dans les 30 jours.", "key_points": [], "claims": []}],
            "risk_chips": []}
    assert G.check_numbers(src, good) == []


def test_check_numbers_flags_fabricated_visual_amounts():
    """Observed live (2026-08-30): a waterfall on a template contract with
    ZERO amounts carried fully invented figures (1 000 000 / -50 000 /
    850 000) and an invented J+180 horizon — invisible to the prose-only
    check. Visual specs are client-facing figures and must be checked."""
    src = ("Contrat modèle. Prix de [MONTANT] euros. Due diligence dans les "
           "soixante (60) jours. Notification dans les trente (30) jours.")
    out = {
        "summary": "", "sections": [], "risk_chips": [],
        "visuals": [
            {"type": "waterfall", "anchor": 1, "priority": 1,
             "spec": {"bars": [
                 {"label": "Prix principal", "value": 1000000, "type": "base"},
                 {"label": "Ajustement", "value": -50000, "type": "negative"},
                 {"label": "Net à payer", "value": 850000, "type": "total"},
             ]}},
            {"type": "timeline", "anchor": 2, "priority": 2,
             "spec": {"milestones": [
                 {"date": "J0", "label": "Signature", "status": "past"},
                 {"date": "J+60", "label": "Due Diligence", "status": "past"},
                 {"date": "J+180", "label": "Conditions suspensives",
                  "status": "future"},
             ]}},
        ],
    }
    flagged = {w["value"] for w in G.check_numbers(src, out)}
    # invented figures flagged (the -50000 adjustment by its magnitude)
    assert {"1000000", "50000", "850000", "180"} <= flagged
    # sourced / structural / small ints pass: 60 jours, J+60, J0, statuses
    assert "60" not in flagged
    # every visual warning names the visual it came from
    assert all("visuel" in w["context"] for w in G.check_numbers(src, out))


def test_ground_claims_drops_quoteless_model_citations():
    """A model-emitted citation survives ONLY if it self-verifies against the
    retrieval: verbatim quote present AND the article actually retrieved —
    anything else can never pass the firewall and only poisons the folio
    verdict (observed live: bare refs, span-id codes, and contract-text
    'quotes'). The article field is also cleaned: the model emits 'Art.
    1641' as the VALUE, which the folio would print as 'art. Art. 1641'."""
    res = {
        "sections": [{"claims": [
            {"text": "Clause jugée risquée.", "sources": [], "kind": "risque"},
        ]}],
        "citations": [
            {"code": "Code civil", "article": "1231-1"},  # no quote -> dropped
            {"code": "Code civil", "article": "1709",
             "exact_quote_from_context": "s'oblige à faire jouir l'autre d'une chose"},
            {"code": "Code civil", "article": "Art. 1641",
             "exact_quote_from_context": "Le vendeur est tenu de la garantie"},
            {"code": "Code civil", "article": "1231-5",  # NOT retrieved -> dropped
             "exact_quote_from_context": "Lorsque le contrat stipule une certaine somme"},
            {"code": "C7", "article": "7",  # span id as code -> dropped
             "exact_quote_from_context": "n'importe quoi"},
        ],
    }
    G.ground_claims(res, SPANS)
    assert res["citations"] == [
        {"code": "Code civil", "article": "1709",
         "exact_quote_from_context": "s'oblige à faire jouir l'autre d'une chose"},
        {"code": "Code civil", "article": "1641",  # Art. prefix stripped
         "exact_quote_from_context": "Le vendeur est tenu de la garantie"},
    ]


def test_validate_output_language():
    ok, _ = G.validate_output_language(
        "Le contrat prévoit le paiement du loyer mensuel.", "fr")
    assert ok
    ok, reason = G.validate_output_language("这是一个合同条款", "fr")
    assert not ok and "chinois" in reason.lower()
    ok, _ = G.validate_output_language(
        "The contract provides for payment within thirty days.", "fr")
    assert not ok


def test_schema_rejects_unsourced_legal_effect():
    import pytest
    with pytest.raises(Exception):
        Claim(text="Le preneur doit payer le loyer.", kind="obligation", sources=[])
    # "risque" claims are client-facing judgment and may stay unsourced.
    c = Claim(text="Risque de revalorisation annuelle du loyer.", kind="risque")
    assert c.sources == []
    # Sources are normalized (uppercased, stripped, capped at 4).
    assert Claim(text="Obligation de payer le prix.",
                 sources=[" l2 "], kind="obligation",
                 quote="q").sources == ["L2"]


def test_schema_rejects_sources_without_quote():
    """2026-08-30 tightening: a claim citing spans with an EMPTY quote is
    unverifiable noise (observed: 19/23 claims in one run). The schema now
    refuses it so instructor's retry loop forces verbatim quotes."""
    import pytest
    with pytest.raises(Exception):
        Claim(text="Le Cédant cède la pleine propriété des Actions.",
              kind="obligation", sources=["L1"], quote="")
    with pytest.raises(Exception):
        Claim(text="Le Cédant cède la pleine propriété des Actions.",
              kind="obligation", sources=["L1"])  # quote absent entirely
    # Sourced + quoted is the only verifiable shape.
    ok = Claim(text="Le Cédant cède la pleine propriété des Actions.",
               kind="obligation", sources=["L1"],
               quote="Le Cédant cède au Cessionnaire la pleine propriété des Actions")
    assert ok.quote


def test_render_folio_flags_unfilled_template():
    """Template-state honesty: an unfilled template leads the footnote."""
    result = {
        "mode": "contract", "title": "Contrat Test", "subtitle": "S",
        "summary": "Modele de cession de titres.",
        "sections": [{"title": "Prix", "text": "Prix de [MONTANT] euros.",
                      "claims": [], "key_points": []}],
        "risk_chips": [], "visuals": [], "overview_flowchart": None,
        "retrieved_articles": [], "template_placeholders": 76,
    }
    pages, _, _ = render_folio(result)
    joined = "".join(pages)
    assert "MODÈLE NON REMPLI" in joined
    assert "76" in joined


def test_render_folio_shows_basis_marks_and_verdict():
    result = {
        "mode": "contract", "title": "Contrat Test", "subtitle": "S",
        "summary": "Resume du contrat.",
        "sections": [
            {"title": "Loyer", "text": "Le preneur paie le loyer.",
             "key_points": [],
             "claims": [{"text": "Le preneur paie le loyer le 5.",
                         "sources": ["L1"], "kind": "obligation",
                         "quote": "un certain prix",
                         "supported": True,
                         "cited": ["Code civil · art. 1709"]}]},
            {"title": "Resiliation", "text": "Le bailleur peut resiler.",
             "key_points": [],
             "claims": [{"text": "Resiliation sans motif.",
                         "sources": ["L2"], "kind": "obligation",
                         "supported": False, "cited": []}]},
        ],
        "risk_chips": [], "overview_flowchart": None, "visuals": [],
        "retrieved_articles": [{"code": "Code civil", "article": "1709",
                                "text": "Le louage des choses."}],
        "grounding": {"claims_total": 2, "claims_supported": 1,
                      "claims_unsupported": 1, "claims_unsourced": 0,
                      "score": 0.5},
        "firewall_valid": True,
        "number_warnings": [{"value": "999000",
                             "context": "indemnite 999 000 EUR"}],
    }
    pages, dropped, _ = render_folio(result)
    assert 1 <= len(pages) <= CAPS["max_total_pages"]
    for p in pages:
        ET.fromstring(p.encode())
    assert any("Fondement" in p for p in pages), "per-section basis line missing"
    assert any("non vérifi" in p for p in pages), "unverified mark missing"
    assert any("1/2" in p for p in pages), "grounding score missing from verdict"


def test_render_folio_legacy_payload_still_renders():
    """Sections without claims (legacy folios in outputs/) render unchanged."""
    result = {
        "mode": "contract", "title": "Old", "subtitle": "S", "summary": "s",
        "sections": [{"title": "A", "text": "x", "key_points": []}],
        "risk_chips": [], "overview_flowchart": None, "visuals": [],
    }
    pages, _, _ = render_folio(result)
    assert 1 <= len(pages) <= CAPS["max_total_pages"]
    for p in pages:
        ET.fromstring(p.encode())


def test_derived_citations_match_firewall_semantics():
    """ground_claims-derived citations satisfy the firewall's quote check."""
    res = {"sections": [{"claims": [
        {"text": "Le preneur paie un prix.", "sources": ["L1"],
         "kind": "obligation",
         "quote": "moyennant un certain prix que celle-ci s'oblige de lui payer"},
    ]}], "citations": []}
    G.ground_claims(res, SPANS)
    assert len(res["citations"]) == 1
    cit = res["citations"][0]
    nc, na = normalize_citation(cit["code"], cit["article"])
    assert (nc, na) == ("Code civil", "1709")
    assert G.quote_in_text(cit["exact_quote_from_context"], SPANS["L1"]["text"])


def test_check_numbers_no_phantom_from_grouped_digits():
    """P4a eval finding (bail_02, 2026-08-30): a visual table cell holding
    "24 000" was regex-scanned by \\d{3,}, which matched the FRAGMENT "000",
    canon'd it to "0", and flagged a phantom figure — the folio then told a
    lawyer to "verify the number 0". The walker must match WHOLE numbers
    (with their thousand separators), and the source set must index the
    canonical form of every digit group."""
    src = ("Le loyer annuel initial est fixé à 24 000 euros hors taxes, "
           "payable par douzième de 2 000 euros.")
    out = {"summary": "", "sections": [], "risk_chips": [],
           "visuals": [{"type": "table", "anchor": 1, "priority": 1,
                        "spec": {"rows": [["Loyer annuel", "24 000"],
                                          ["Loyer mensuel", "2 000"]]}}]}
    assert G.check_numbers(src, out) == [], "phantom fragment figure flagged"

    # separator variants of a sourced value must not be flagged either
    out2 = {"summary": "", "sections": [], "risk_chips": [],
            "visuals": [{"type": "table", "anchor": 1, "priority": 1,
                         "spec": {"rows": [["Prix", "450.000"]]}}]}
    assert G.check_numbers("Le prix est fixé à 450 000 euros.", out2) == []

    # a genuinely invented whole-number figure in a visual is still caught
    out3 = {"summary": "", "sections": [], "risk_chips": [],
            "visuals": [{"type": "waterfall", "anchor": 1, "priority": 1,
                         "spec": {"bars": [{"label": "Prix", "value": 1000000}]}}]}
    flagged = {w["value"] for w in G.check_numbers("Prix de 450 000 euros.", out3)}
    assert flagged == {"1000000"}


def test_check_numbers_flags_truncated_currency_mutation():
    """P4a vision round (fc_02, 2026-08-30): the folio's RÉSUMÉ printed
    '450 €' while the body said '450 000 €' — a truncation mutation invisible
    to the number guard because '450' is a digit-group fragment of the source
    '450 000'. Currency-anchored figures must now match a FULL source
    number; a fragment no longer rescues them."""
    src = "Le prix de la cession est fixé à 450 000 euros, payables selon un séquestre."
    bad = {"summary": "Le prix est de 450 €, versé sur le compte séquestre.",
           "sections": [], "risk_chips": []}
    flagged = {w["value"] for w in G.check_numbers(src, bad)}
    assert "450" in flagged, "truncated amount must be flagged"

    # the full amount still passes; a standalone sourced amount passes
    good = {"summary": "Le prix est de 450 000 euros.", "sections": [],
            "risk_chips": []}
    assert G.check_numbers(src, good) == []
    src2 = "Une indemnité forfaitaire de 500 euros par jour de retard."
    ok2 = {"summary": "L'indemnité est de 500 € par jour.", "sections": [],
           "risk_chips": []}
    assert G.check_numbers(src2, ok2) == []

    # a mutated VISUAL bar value (450 instead of 450 000) is caught too
    out = {"summary": "", "sections": [], "risk_chips": [],
           "visuals": [{"type": "waterfall", "anchor": 1, "priority": 1,
                        "spec": {"bars": [{"label": "Prix", "value": 450}]}}]}
    flagged_v = {w["value"] for w in G.check_numbers(src, out)}
    assert "450" in flagged_v, "fragment must not rescue a mutated visual value"


def test_check_numbers_visual_string_with_currency_amount():
    """Regression (iteration 03): _figures_in grew a currency flag (3-tuple)
    but the visual walker's string branch still unpacked 2 — every case with
    a unit-anchored figure inside a visual STRING died with 'too many values
    to unpack'. Also: such amounts are client-facing figures, so they now
    verify against FULL source numbers (strict)."""
    src = "Le loyer annuel est fixé à 24 000 euros hors taxes."
    out = {"summary": "", "sections": [], "risk_chips": [],
           "visuals": [{"type": "table", "anchor": 1, "priority": 1,
                        "spec": {"rows": [["Loyer annuel",
                                           "Loyer : 24 000 € par an"]]}}]}
    assert G.check_numbers(src, out) == []
    # an invented amount in a visual string is flagged
    out2 = {"summary": "", "sections": [], "risk_chips": [],
            "visuals": [{"type": "timeline", "anchor": 1, "priority": 1,
                         "spec": {"milestones": [
                             {"label": "Prix 999 000 € versé", "date": "J0"}]}}]}
    flagged = {w["value"] for w in G.check_numbers("Prix de 450 000 euros.", out2)}
    assert flagged == {"999000"}
    # the truncated-mutation guard extends to visual strings
    out3 = {"summary": "", "sections": [], "risk_chips": [],
            "visuals": [{"type": "table", "anchor": 1, "priority": 1,
                         "spec": {"rows": [["Prix", "450 €"]]}}]}
    flagged3 = {w["value"] for w in G.check_numbers(
        "Le prix de la cession est fixé à 450 000 euros.", out3)}
    assert flagged3 == {"450"}


# ── P3: entailment gate — rebind / downgrade (iteration_03 failure: rule   ──
#    claims citing [L#] with a quote copied from the CONTRACT) ─────────────

P3_CLAUSE_SPANS = {
    "L1": SPANS["L1"],
    "L2": SPANS["L2"],
    "C1": {
        "kind": "clause", "code": "Contrat",
        "article": "Clause 3 — LOYER",
        "text": "Le loyer annuel est de 24 000 € HT, payable d'avance par "
                "douzième de 2 000 € le premier jour ouvré de chaque mois.",
        "score": 1.0,
    },
    "C2": {
        "kind": "clause", "code": "Contrat",
        "article": "Clause 7 — TRAVAUX",
        "text": "Le preneur réalise les travaux d'aménagement intérieur à "
                "ses frais, sous réserve d'accord écrit du bailleur.",
        "score": 1.0,
    },
}


def test_p3_rebind_contract_quote_to_clause():
    """The measured iteration_03 failure: an obligation claim cites [L1] but
    its quote is copied MOT POUR MOT from the contract. The quote is genuine
    — only the source binding is wrong. Rebind to the clause; the claim is
    supported as a contract FACT and derives no law citation."""
    res = {"sections": [{"claims": [
        {"text": "Le loyer est payable d'avance par douzième.",
         "sources": ["L1"], "kind": "obligation",
         "quote": "payable d'avance par douzième de 2 000 € le premier "
                  "jour ouvré de chaque mois"},
    ]}]}
    summary = G.ground_claims(res, P3_CLAUSE_SPANS)
    claim = res["sections"][0]["claims"][0]
    assert claim["supported"] is True
    assert claim["sources"] == ["C1"]
    assert claim["cited"] == ["Contrat · Clause 3 — LOYER"]
    assert claim["repair"] == {"action": "rebind", "from": ["L1"],
                               "to": ["C1"], "to_kind": "clause"}
    assert summary["claims_rebound_clause"] == 1
    assert summary["claims_supported"] == 1
    # a clause-rebound claim derives NO firewall citation
    assert res["citations"] == []


def test_p3_rebind_unsourced_fact_with_clause_quote():
    """Iteration_03's other mass: fact claims emitted WITHOUT sources but
    carrying a verbatim contract quote (bail_02: 9/24). A verbatim-backed
    fact is grounded by construction — bind it to its clause."""
    res = {"sections": [{"claims": [
        {"text": "Le preneur réalise les travaux à ses frais.",
         "sources": [], "kind": "condition",
         "quote": "Le preneur réalise les travaux d'aménagement intérieur "
                  "à ses frais"},
    ]}]}
    summary = G.ground_claims(res, P3_CLAUSE_SPANS)
    claim = res["sections"][0]["claims"][0]
    assert claim["supported"] is True
    assert claim["sources"] == ["C2"]
    assert claim["cited"] == ["Contrat · Clause 7 — TRAVAUX"]
    assert summary["claims_rebound_clause"] == 1


def test_p3_rebind_to_other_law_derives_citation():
    """The quote is verbatim from a law article — just not the cited one.
    Rebind to the RIGHT article and derive its citation (verified pair)."""
    res = {"sections": [{"claims": [
        {"text": "Le vendeur garantit les vices cachés.",
         "sources": ["L1"], "kind": "obligation",
         "quote": "Le vendeur est tenu de la garantie à raison des défauts "
                  "cachés de la chose vendue"},
    ]}]}
    summary = G.ground_claims(res, P3_CLAUSE_SPANS)
    claim = res["sections"][0]["claims"][0]
    assert claim["supported"] is True
    assert claim["sources"] == ["L2"]
    assert summary["claims_rebound_law"] == 1
    assert res["citations"] == [{
        "code": "Code civil", "article": "1641",
        "exact_quote_from_context": claim["quote"],
        "_span": "L2",
    }]


def test_p3_downgrade_when_quote_matches_nothing():
    """A rule claim whose quote matches NO span is a fabrication attempt:
    strip the sources, clear the legal-effect kind (an unsourced rule is a
    schema violation), keep the audit trail — the folio shows the sentence
    as unverified information, never as sourced law."""
    res = {"sections": [{"claims": [
        {"text": "Le bail est résilié de plein droit sans indemnité.",
         "sources": ["L1"], "kind": "interdiction",
         "quote": "Le présent bail est résilié de plein droit et sans "
                  "indemnité aucune en cas de manquement"},
    ]}]}
    summary = G.ground_claims(res, P3_CLAUSE_SPANS)
    claim = res["sections"][0]["claims"][0]
    assert claim["supported"] is False
    assert claim["sources"] == []
    assert claim["cited"] == []
    assert claim["kind"] is None
    assert claim["repair"] == {"action": "downgrade",
                               "failed_sources": ["L1"],
                               "failed_kind": "interdiction"}
    assert summary["claims_unsupported"] == 0
    assert summary["claims_downgraded"] == 1
    assert res["citations"] == []
    # the downgraded claim survives the schema re-validation the synthesis
    # path applies AFTER ground_claims()
    Claim.model_validate(claim)


def test_p3_short_fragment_never_rebinds():
    """A trivial fragment ('trois ans') must not bind a claim to whichever
    span happens to contain it — only verbatim SUBSTANCE grounds a claim."""
    spans = dict(P3_CLAUSE_SPANS)
    spans["L3"] = {"code": "Code civil", "article": "1713",
                   "text": "On peut louer pour trois ans au moins.",
                   "score": 0.7}
    res = {"sections": [{"claims": [
        {"text": "Durée minimale de trois ans.",
         "sources": ["L2"], "kind": "duree", "quote": "trois ans"},
    ]}]}
    summary = G.ground_claims(res, spans)
    claim = res["sections"][0]["claims"][0]
    # quote not in the CITED span (L2), too short to rebind → downgrade
    assert claim["supported"] is False
    assert claim["sources"] == []
    assert summary["claims_downgraded"] == 1
    assert summary["claims_rebound_clause"] == 0
    assert summary["claims_rebound_law"] == 0
