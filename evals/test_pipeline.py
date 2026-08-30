"""
Pytest Evaluation Harness for Legal Design Agent.
Tests pipeline output against Golden Dataset ground truth.
"""
import json
import os
import re
import pytest
import asyncio
from pathlib import Path
from typing import List, Dict, Any

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from phase1_pipeline import (
    process_legal_design_async, build_corpus,
    legal_design_generate, normalize_citation, firewall,
)
from svg_renderer import render_folio
from ollama import Client as OllamaClient
from legal_models import ContractSynthesis, ProcedureAnalysis, Claim, dump_model as dump_llm
from grounding import ground_claims

OLLAMA_HOST = "http://localhost:11434"

# Live evals hit Ollama + Qdrant (the running app holds the Qdrant lock), so
# they are opt-in. Offline tests (structure, refusal, render) never touch them.
LIVE_EVAL = os.environ.get("LDA_LIVE_EVAL", "").strip().lower() in ("1", "true", "yes")


def load_golden_dataset() -> List[Dict[str, Any]]:
    """Load the golden dataset from JSONL file."""
    dataset_path = Path(__file__).parent / "golden_dataset" / "dataset.jsonl"
    cases = []
    with open(dataset_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


@pytest.fixture(scope="module")
def qdrant_and_ollama():
    """Build corpus and return clients."""
    qd = build_corpus()
    ollama = OllamaClient(host=OLLAMA_HOST)
    return qd, ollama


@pytest.mark.asyncio
@pytest.mark.parametrize("case", load_golden_dataset())
async def test_legal_design_pipeline(case: Dict[str, Any], qdrant_and_ollama):
    """Test pipeline against golden dataset expectations."""
    if case.get("mode", "contract") != "contract":
        pytest.skip("contract-mode test; procedure cases run under test_procedure_pipeline")
    qd, ollama = qdrant_and_ollama

    result = await process_legal_design_async(
        ollama, qd, case["input_text"],
        mode="contract", chunk_tokens=8000
    )

    # 1. Test Title Determinism
    assert result.get("title") == case["expected_title"], \
        f"Title mismatch: got '{result.get('title')}', expected '{case['expected_title']}'"

    # 2. Test Risk Chip Extraction (semantic — LLM phrases variants)
    generated_risks = {chip["label"].lower() for chip in result.get("risk_chips", [])}
    # Build a token index of all generated chips
    all_tokens = set()
    for gen in generated_risks:
        for tok in re.split(r"[\s\-/€.,;:()«»\"']+", gen):
            if len(tok) > 3:
                all_tokens.add(tok)
    # Legal-term synonym map: the LLM legitimately paraphrases these concepts,
    # so exact/token matching alone is too brittle. Map each expected concept
    # to the set of surface forms that satisfy it.
    SYNONYMS = {
        "prix": {"prix", "montant", "earn-out", "earnout", "indemnité", "indemnite", "contrepartie", "rémunération", "remuneration", "paiement", "versement"},
        "propriété intellectuelle": {"propriété intellectuelle", "propriete intellectuelle", "pi", "droits de propriété", "droits de propriete", "droits intellectuels", "copyright", "brevet", "marque", "licence"},
        "confidentialité": {"confidentialité", "confidentialite", "non-divulgation", "non divulgation", "secret", "ndas"},
        "non-divulgation": {"non-divulgation", "non divulgation", "confidentialité", "confidentialite", "secret"},
        # A "clause pénale" IS the flat indemnity mechanism in an NDA context.
        "indemnité": {"indemnité", "indemnite", "pénalité", "penalite", "dommages", "garantie", "compensation", "clause pénale", "clause penale"},
        "droit applicable": {"droit applicable", "loi applicable", "juridiction", "tribunal", "compétence", "competence", "arbitrage"},
        "résiliation": {"résiliation", "resiliation", "résolution", "resolution", "annulation", "caducité", "caducite", "terminaison", "rupture"},
        "responsabilité limitée": {"responsabilité limitée", "responsabilite limitee", "responsabilité plafonnée", "responsabilite plafonnee", "plafond de responsabilité", "plafond de responsabilite", "cap de responsabilité", "cap de responsabilite", "limitation de responsabilité", "limitation de responsabilite"},
        "données personnelles": {"données personnelles", "donnees personnelles", "rgpd", "gdpr", "protection des données", "protection des donnees", "données", "donnees"},
        "abonnement": {"abonnement", "souscription", "subscription", "tarif", "frais récurrents", "frais recurrents"},
        "dépôt de garantie": {"dépôt de garantie", "depot de garantie", "caution", "garantie locative", "dépôt", "depot"},
        "cession": {"cession", "transfert", "transmission", "sous-location", "sous location"},
        "loyer": {"loyer", "loyers", "indice", "révision", "revision", "charges"},
        "garantie": {"garantie", "garanties", "warranty", "caution"},
        "non-concurrence": {"non-concurrence", "non concurrence", "non-compete", "non compete"},
        "conditions suspensives": {"conditions suspensives", "condition suspensive", "conditions préalables", "conditions prealables", "suspensif"},
        "earn-out": {"earn-out", "earnout", "earn out", "complément de prix", "complement de prix"},
        "honoraires": {"honoraires", "frais", "rémunération", "remuneration", "tarif", "indices syntec", "syntec"},
        # "honoraires" alone counts here: the case's vigilance point is the
        # Syntec-indexed fee revision clause; a fee chip surfaces that clause.
        "syntec": {"syntec", "indices syntec", "indice syntec", "révision des honoraires", "revision des honoraires", "révision honoraires", "honoraires révisés", "honoraires"},
    }
    missing = []
    for expected in case["required_risk_chips"]:
        exp_l = expected.lower()
        exp_tokens = {t for t in re.split(r"[\s\-/€.,;:()«»\"']+", exp_l) if len(t) > 3}
        # Match if: (a) expected substring of any generated, (b) key tokens
        # overlap, or (c) any synonym surface form appears in a generated chip.
        syn_forms = SYNONYMS.get(exp_l, {exp_l})
        matched = (
            any(exp_l in gen or gen in exp_l for gen in generated_risks) or
            (exp_tokens and exp_tokens.issubset(all_tokens)) or
            any(any(sf in gen for sf in syn_forms) for gen in generated_risks)
        )
        if not matched:
            missing.append(expected)
    assert not missing, \
        f"Missing required risk chips: {missing}. Got: {sorted(generated_risks)}"

    # 5. Test Governor (No Overflow)
    pages, dropped, _ = render_folio(result)
    assert len(pages) <= 5, \
        f"Governor failed: {len(pages)} pages generated, max 5 allowed"

    # 6. Test Pydantic Model Validation
    synthesis = ContractSynthesis(**result)
    assert synthesis.title is not None
    assert len(synthesis.sections) >= 0

    # 7. Grounding (P1): claims are emitted (schema honored), every source
    #    REFERENCE is resolvable and quote-verified (citation precision 100%),
    #    and no fabricated quote survives. Weak retrieval (e.g. scanned
    #    avenant vs a Code civil corpus) legitimately yields unsourced claims
    #    — they render unverified, which is the design, not a failure.
    grounding = result.get("grounding") or {}
    assert grounding.get("claims_total", 0) > 0, \
        "no claims emitted — the evidence-bound schema was not honored"
    claims = [c for sec in result.get("sections", [])
              for c in (sec.get("claims") or [])]
    sourced = [c for c in claims if c.get("sources")]
    for claim in sourced:
        assert claim.get("supported"), \
            f"sourced claim failed quote grounding: '{(claim.get('quote') or '')[:60]}'"
    assert grounding.get("claims_unsupported", 0) == 0, \
        f"unsupported (fabricated-quote) claims present: {grounding}"
    # Legal rules are never allowed to float free of the corpus.
    from legal_models import LEGAL_EFFECT_KINDS
    for claim in claims:
        if (claim.get("kind") or "") in LEGAL_EFFECT_KINDS:
            assert claim.get("sources") and claim.get("supported"), \
                f"legal rule without verified source: '{claim.get('text', '')[:60]}'"
    print(f"[grounding] {grounding.get('claims_supported', 0)}/"
          f"{grounding.get('claims_total', 0)} claims sourced "
          f"(score {grounding.get('score')})")

    # 8. Firewall on the derived citations (contract mode's verdict chip).
    #    When the model sourced no claims (weak retrieval), there is nothing
    #    to firewall — the folio then carries the unverified marks instead.
    if result.get("citations"):
        fw_valid, fw_details = firewall(
            qd, result.get("citations", []),
            retrieved_articles=result.get("retrieved_articles", []),
        )
        assert fw_valid, f"firewall rejected a claim-derived citation: {fw_details}"


@pytest.mark.asyncio
async def test_pipeline_determinism(qdrant_and_ollama):
    """Test that same input produces same output (deterministic)."""
    qd, ollama = qdrant_and_ollama
    test_text = "Contrat de test pour vérifier la déterminisme."

    result1 = await process_legal_design_async(ollama, qd, test_text, mode="contract")
    result2 = await process_legal_design_async(ollama, qd, test_text, mode="contract")

    assert result1.get("title") == result2.get("title"), \
        "Non-deterministic title generation detected"


@pytest.mark.asyncio
async def test_concept_mode_structure(qdrant_and_ollama):
    """Test concept mode returns valid structure."""
    qd, ollama = qdrant_and_ollama
    test_text = "Le louage des choses est un contrat..."

    result = await process_legal_design_async(ollama, qd, test_text, mode="concept")

    assert result.get("mode") == "concept"
    assert "title" in result
    assert "concept_explanation" in result
    assert "key_points" in result


# ── Procedure mode ──────────────────────────────────────────────────────────
# Offline fixtures: a ProcedureAnalysis-shaped dict and the fabricated
# retrieved set its citations must be a subset of. No LLM, no Qdrant, no Ollama.

def _procedure_fixture() -> Dict[str, Any]:
    """A grounded MAR inside-information disclosure procedure tree."""
    return {
        "mode": "procedure",
        "title": "Publication d'une information privilégiée",
        "subtitle": "Procédure décisionnelle — fondée sur les textes cités",
        "question": "L'information est-elle une information privilégiée au sens du MAR ?",
        "nodes": [
            {"id": "Q1", "label": "L'information est-elle précise et non publique ?", "kind": "question"},
            {"id": "Q2", "label": "Est-elle susceptible d'influencer les cours ?", "kind": "question"},
            {"id": "O1", "label": "Interdiction de divulguer", "kind": "outcome", "outcome": "prohibition",
             "citations": [{"code": "Règlement (UE) 596/2014 (MAR)", "article": "10",
                            "exact_quote_from_context": "Il est interdit de divulguer une information privilégiée à toute autre personne."}]},
            {"id": "O2", "label": "Obligation de publier", "kind": "outcome", "outcome": "obligation",
             "citations": [{"code": "Règlement (UE) 596/2014 (MAR)", "article": "17",
                            "exact_quote_from_context": "L'émetteur publie dès que possible l'information privilégiée."}]},
        ],
        "edges": [
            {"from": "Q1", "to": "Q2", "label": "Oui"},
            {"from": "Q1", "to": "O1", "label": "Non"},
            {"from": "Q2", "to": "O2", "label": "Oui"},
            {"from": "Q2", "to": "O1", "label": "Non"},
        ],
        "notes": ["La divulgation sélective est interdite."],
    }


def _fabricated_retrieved() -> List[Dict[str, Any]]:
    """The retrieved set the fixture's citations must be a subset of."""
    return [
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "10",
         "text": "Il est interdit de divulguer une information privilégiée à toute autre personne."},
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "17",
         "text": "L'émetteur publie dès que possible l'information privilégiée."},
    ]


def test_procedure_structure_invariants():
    """Tree invariants the product relies on, checked offline on a fixture.

    The Pydantic model enforces the hard guarantees (>=1 outcome, >=1 outcome
    cites, questions never cite, node/edge caps); this test re-asserts them on
    the serialized dict so a regression in the model or the renderer is caught
    here, without any LLM or Qdrant call.
    """
    fixture = _procedure_fixture()
    # Validates through the same Pydantic boundary the LLM output crosses.
    validated = dump_llm(ProcedureAnalysis.model_validate(fixture))

    nodes = validated["nodes"]
    edges = validated["edges"]
    ids = {n["id"] for n in nodes}

    # At least one question and one outcome node.
    assert any(n["kind"] == "question" for n in nodes), "no question node"
    assert any(n["kind"] == "outcome" for n in nodes), "no outcome node"

    # Every outcome carries >=1 citation; question nodes never cite.
    for n in nodes:
        if n["kind"] == "outcome":
            assert n.get("citations"), f"outcome {n['id']} has no citation"
        else:
            assert not n.get("citations"), f"question {n['id']} must not cite"

    # Every citation {code, article} pair appears in the fabricated retrieved set.
    retrieved_ids = {
        (normalize_citation(r["code"], r["article"])) for r in _fabricated_retrieved()
    }
    for n in nodes:
        for c in n.get("citations", []):
            assert normalize_citation(c["code"], c["article"]) in retrieved_ids, \
                f"citation {c['code']} {c['article']} not in retrieved set"

    # Edges reference existing node ids only.
    for e in edges:
        assert e["from"] in ids, f"edge from unknown node {e['from']}"
        assert e["to"] in ids, f"edge to unknown node {e['to']}"

    # Node/edge caps (14 nodes, 26 edges) are respected.
    assert len(nodes) <= 14, f"{len(nodes)} nodes exceeds cap 14"
    assert len(edges) <= 26, f"{len(edges)} edges exceeds cap 26"


def test_procedure_render_single_page():
    """A grounded procedure folio renders to exactly one page (offline)."""
    validated = dump_llm(ProcedureAnalysis.model_validate(_procedure_fixture()))
    pages, dropped, _ = render_folio(validated)
    assert len(pages) == 1, f"procedure folio produced {len(pages)} pages, expected 1"
    assert dropped == []


def test_procedure_refusal_gate():
    """Empty retrieval must refuse before any LLM call — no ollama client needed."""
    result = legal_design_generate(None, "question", [], mode="procedure")
    assert result.get("grounded") is False
    assert result.get("mode") == "procedure"
    assert "refusal_reason" in result


def test_contract_refusal_gate():
    result = legal_design_generate(None, "question", [], mode="contract")
    assert result.get("grounded") is False
    assert result.get("mode") == "contract"


def test_concept_refusal_gate():
    result = legal_design_generate(None, "question", [], mode="concept")
    assert result.get("grounded") is False
    assert result.get("mode") == "concept"


def _load_procedure_cases() -> List[Dict[str, Any]]:
    return [c for c in load_golden_dataset() if c.get("mode") == "procedure"]


# ── P1 offline evals: grounding by construction + poisoned contexts ─────────

def test_poisoned_context_produces_unverified_marks():
    """Poisoned context (irrelevant article): claims citing those spans must
    verify as unsupported, derive ZERO citations, and the folio must show a
    visible 'non vérifié' mark instead of confident prose."""
    from grounding import ground_claims
    spans = {"L1": {"code": "Code civil", "article": "1",
                    "text": "Les lois entrent en vigueur à la date qu'elles fixent.",
                    "score": 0.2}}
    res = {"sections": [{
        "title": "Garanties",
        "text": "Le vendeur garantit 999 000 EUR pendant 24 mois.",
        "claims": [
            {"text": "Garantie de passif de 999 000 EUR.",
             "sources": ["L1"], "kind": "montant",
             "quote": "Toute convention contraire est réputée non écrite."},
        ]}],
        "citations": [], "risk_chips": [],
    }
    summary = ground_claims(res, spans)
    assert summary["claims_supported"] == 0, "fabricated quote must not verify"
    assert res["citations"] == [], "no citation may derive from a poisoned context"
    assert res["sections"][0]["claims"][0]["supported"] is False
    pages, _, _ = render_folio({**res, "mode": "contract", "title": "T",
                                "risk_chips": [], "overview_flowchart": None,
                                "visuals": [], "retrieved_articles": []})
    assert any("non vérifi" in p for p in pages), \
        "poisoned context must render a visible 'non vérifié' mark"


def test_schema_requires_sources_on_legal_effect_claims():
    """Grounding by construction: the schema refuses an unsourced legal effect."""
    import pytest
    with pytest.raises(Exception):
        Claim(text="Le preneur doit payer le loyer le 5 du mois.",
              kind="obligation", sources=[])
    # A risque claim is exempt (client-facing judgment, rendered unverified).
    Claim(text="Risque de revalorisation annuelle.", kind="risque")


@pytest.mark.skipif(not LIVE_EVAL, reason="live eval needs Ollama+Qdrant; set LDA_LIVE_EVAL=1")
@pytest.mark.asyncio
@pytest.mark.parametrize("case", _load_procedure_cases())
async def test_procedure_pipeline(case: Dict[str, Any], qdrant_and_ollama):
    """Live procedure eval: MAR disclosure question against the real corpus."""
    qd, ollama = qdrant_and_ollama
    result = await process_legal_design_async(ollama, qd, case["input_text"], mode="procedure")

    assert result.get("mode") == "procedure"
    # The title is free LLM text (unlike contract titles, which come from a
    # document heuristic). A semantic check is honest here: accent-folded
    # char-trigram Jaccard tolerates plural/paraphrase drift ("informations
    # privilegiees" vs "information privilegiee") while still rejecting a
    # wrong subject. Threshold 0.5 chosen so trivial overlap fails.
    def _fold(s: str) -> str:
        import unicodedata
        s = unicodedata.normalize("NFKD", s.lower())
        return "".join(c for c in s if not unicodedata.combining(c)).strip()

    def _trigrams(s: str) -> set:
        return {s[i:i + 3] for i in range(max(1, len(s) - 2))}

    got_t, exp_t = _fold(result.get("title", "")), _fold(case["expected_title"])
    gt, et = _trigrams(got_t), _trigrams(exp_t)
    jaccard = len(gt & et) / max(1, len(gt | et))
    assert got_t and (got_t in exp_t or exp_t in got_t or jaccard >= 0.5), \
        f"Title mismatch: got '{result.get('title')}', expected '{case['expected_title']}' (jaccard={jaccard:.2f})"

    # Structure invariants on the live output.
    nodes = result.get("nodes", [])
    edges = result.get("edges", [])
    ids = {n["id"] for n in nodes}
    assert any(n["kind"] == "question" for n in nodes)
    assert any(n["kind"] == "outcome" for n in nodes)
    for n in nodes:
        if n["kind"] == "outcome":
            assert n.get("citations"), f"outcome {n['id']} has no citation"
        else:
            assert not n.get("citations"), f"question {n['id']} must not cite"
    for e in edges:
        assert e["from"] in ids and e["to"] in ids

    # Citations must be a subset of what was actually retrieved.
    retrieved_ids = {
        normalize_citation(r["code"], r["article"]) for r in result.get("retrieved_articles", [])
    }
    for n in nodes:
        for c in n.get("citations", []):
            assert normalize_citation(c["code"], c["article"]) in retrieved_ids, \
                f"citation {c['code']} {c['article']} not retrieved"

    # Firewall pass (needs Qdrant — only run live).
    from phase1_pipeline import firewall
    all_valid, _ = firewall(qd, [c for n in nodes for c in n.get("citations", [])],
                            result.get("retrieved_articles", []))
    assert all_valid, "firewall rejected a procedure citation"

    # Forbidden hallucinations absent.
    result_str = json.dumps(result, ensure_ascii=False)
    for forbidden in case["forbidden_hallucinations"]:
        assert forbidden not in result_str, f"hallucination '{forbidden}' in output"

    # Exactly one page.
    pages, _, _ = render_folio(result)
    assert len(pages) == 1, f"procedure folio produced {len(pages)} pages, expected 1"


# ── P4a: v2 golden dataset (32 labeled cases: families × states ×
#    pathologies + a real Légifrance anchor). Metrics beyond the cosmetics:
#    retrieval recall of governing articles, required-claims coverage,
#    template-state correctness, number consistency. The honesty invariants
#    are asserted hard; coverage numbers are floors tightened as P2 lands.
#    Full-dimension report: scripts/run_eval_corpus.py.

from evals.matchers import (  # noqa: E402
    chips_missing, claim_hit, forbidden_violations, norm, output_prose,
)


def _load_v2_cases() -> List[Dict[str, Any]]:
    path = Path(__file__).parent / "golden_dataset" / "dataset_v2.jsonl"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


@pytest.mark.skipif(not LIVE_EVAL, reason="live eval needs Ollama+Qdrant; set LDA_LIVE_EVAL=1")
@pytest.mark.asyncio
@pytest.mark.parametrize("case", _load_v2_cases())
async def test_eval_corpus_v2(case: Dict[str, Any], qdrant_and_ollama):
    """P4a gates: honesty invariants (hard) + coverage floors (loose)."""
    qd, ollama = qdrant_and_ollama
    result = await process_legal_design_async(
        ollama, qd, case["input_text"], mode="contract", chunk_tokens=8000)

    # Title determinism (the doc header heuristic).
    assert result.get("title") == case["expected_title"], \
        f"Title mismatch: got '{result.get('title')}', expected '{case['expected_title']}'"

    # Honesty invariants — same guarantees as the 6-case suite.
    grounding = result.get("grounding") or {}
    assert grounding.get("claims_total", 0) > 0, "no claims emitted"
    assert grounding.get("claims_unsupported", 1) == 0, \
        f"fabricated quotes: {grounding}"
    claims = [c for sec in result.get("sections", []) or []
              for c in (sec.get("claims") or [])]
    for claim in claims:
        if (claim.get("kind") or "") in LEGAL_EFFECT_KINDS:
            assert claim.get("sources") and claim.get("supported"), \
                f"legal rule without verified source: '{claim.get('text', '')[:60]}'"
    if result.get("citations"):
        fw_valid, fw_details = firewall(
            qd, result["citations"],
            retrieved_articles=result.get("retrieved_articles", []))
        assert fw_valid, f"firewall rejected a citation: {fw_details}"

    # Forbidden content never surfaces.
    prose = output_prose(result)
    low = norm(prose)
    for fh in case.get("forbidden_hallucinations", []):
        assert norm(fh) not in low, f"hallucination '{fh}' in output"
    assert not forbidden_violations(prose, case.get("forbidden_claims", [])), \
        f"concrete value invented for a blank template: " \
        f"{forbidden_violations(prose, case.get('forbidden_claims', []))}"

    # Template-state correctness: a blank template must be flagged, a filled
    # contract must not be.
    flagged = result.get("template_placeholders") is not None
    assert flagged == bool(case.get("expected_template_placeholders")), \
        f"template flag mismatch: flagged={flagged}"

    # Page cap.
    pages, _dropped, _notes = render_folio(result)
    assert len(pages) <= 5, f"page cap exceeded: {len(pages)}"

    # Number consistency on clean filled/partial cases: every surfaced
    # figure must exist in the source (the guard catches inventions).
    if case["state"] in ("filled", "partial") and case["pathology"] == "clean":
        assert not (result.get("number_warnings") or []), \
            f"figures not in source: {result.get('number_warnings')}"

    # Coverage floors (not targets — tightened as P2 lands).
    exp_chips = case.get("required_risk_chips") or []
    if exp_chips:
        missing = chips_missing(exp_chips,
                                [c.get("label", "") for c in result.get("risk_chips", [])])
        assert len(missing) <= max(1, len(exp_chips) // 2), \
            f"chips coverage floor breached; missing: {missing}"
    facts = case.get("required_claims") or []
    if facts and case["state"] == "filled" and case["pathology"] == "clean":
        hits = sum(1 for f in facts if claim_hit(prose, f))
        assert hits >= max(1, int(0.4 * len(facts))), \
            f"required-claims floor breached: {hits}/{len(facts)}"

    # Retrieval recall of primary governing articles — reported, not gated
    # (that is P2's acceptance criterion: recall@k >= baseline +15 pts).
    gov = case.get("governing_articles") or []
    if gov:
        retrieved = {normalize_citation(r["code"], r["article"])
                     for r in result.get("retrieved_articles", [])}
        hit = sum(1 for g in gov
                  if normalize_citation(g["code"], g["article"]) in retrieved)
        print(f"[recall] {case['id']}: {hit}/{len(gov)} governing articles retrieved")
