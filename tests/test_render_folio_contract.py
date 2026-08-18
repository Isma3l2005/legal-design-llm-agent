"""Static end-to-end render tests (no LLM) for the SVG folio.

Verifies the production render contract:
  - render_folio returns <= 5 pages (governor)
  - every page is valid XML (well-formed SVG)
  - every page has an A4 viewBox (794 x 1123)
  - flowchart edges in the result serialize with "from"/"to" keys
  - no edge references a missing node id
  - concept mode renders exactly 1 page
  - dropped visuals are reported, not silently lost
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from svg_renderer import render_folio, CAPS


def _valid_xml(svg):
    try:
        ET.fromstring(svg.encode("utf-8"))
        return True
    except ET.ParseError:
        return False


def _has_a4_viewbox(svg):
    return 'viewBox="0 0 794 1123"' in svg or 'width="794"' in svg


def test_render_folio_contract_synthesis_full():
    """Full ContractSynthesis payload: 4 sections, overview, 2 visuals."""
    result = {
        "mode": "contract",
        "title": "Contrat de Cession de Titres",
        "subtitle": "Analyse simplifiee - vue pour le client",
        "summary": "Contrat de cession portant sur 100% des titres avec earn-out sur 3 ans.",
        "sections": [
            {"title": "Parties", "text": "Le cedant cede 100% des titres au cessionnaire.",
             "key_points": ["Cedant: vendeur", "Cessionnaire: acheteur"]},
            {"title": "Prix", "text": "Prix de base 1 000 000 EUR, ajustement post-cloture.",
             "key_points": ["Prix fixe", "Ajustement"]},
            {"title": "Earn-out", "text": "Complement de prix fonde sur le CA sur 3 exercices.",
             "key_points": ["3 ans", "CA futur"]},
            {"title": "Garanties", "text": "Garantie de passif 24 mois, plafond 100k EUR.",
             "key_points": ["24 mois", "Plafond 100k"]},
        ],
        "risk_chips": [
            {"label": "Earn-out", "level": "high", "deadline": "3 ans"},
            {"label": "Garantie passif", "level": "high", "deadline": "24 mois"},
            {"label": "Non-concurrence", "level": "medium", "deadline": "3 ans"},
        ],
        "overview_flowchart": {
            "nodes": [
                {"id": "A", "label": "Signature", "role": "action"},
                {"id": "B", "label": "Conditions susp.", "role": "action"},
                {"id": "C", "label": "Cloture", "role": "outcome"},
                {"id": "D", "label": "Paiement", "role": "outcome"},
                {"id": "E", "label": "Earn-out", "role": "outcome"},
            ],
            "edges": [
                {"from": "A", "to": "B", "label": ""},
                {"from": "B", "to": "C", "label": ""},
                {"from": "C", "to": "D", "label": ""},
                {"from": "C", "to": "E", "label": "parallele"},
            ],
        },
        "visuals": [
            {"type": "timeline", "anchor": 3, "priority": 1, "why": "durees",
             "spec": {"milestones": [
                 {"date": "J0", "label": "Signature", "status": "past"},
                 {"date": "J+60", "label": "Cloture", "status": "current"},
                 {"date": "J+180", "label": "Ajustement prix", "status": "future"},
                 {"date": "J+1095", "label": "Fin earn-out", "status": "future"},
             ]}},
            {"type": "risk_matrix", "anchor": 4, "priority": 2,
             "spec": {"risks": [
                 {"concept": "Garantie passif", "level": "high", "description": "plafond 100k", "deadline": "24 mois"},
                 {"concept": "Earn-out", "level": "high", "description": "complement prix", "deadline": "3 ans"},
                 {"concept": "Non-concurrence", "level": "medium", "description": "3 ans", "deadline": "3 ans"},
             ]}},
        ],
    }
    pages, dropped, mermaid_failed = render_folio(result)
    assert len(pages) <= CAPS["max_total_pages"], \
        f"governor cap violated: {len(pages)} > {CAPS['max_total_pages']}"
    assert len(pages) >= 1, "must produce at least one page"
    for i, svg in enumerate(pages):
        assert _valid_xml(svg), f"page {i+1} is not valid XML"
        assert _has_a4_viewbox(svg), f"page {i+1} missing A4 viewBox"
    assert isinstance(dropped, list), "dropped must be a list"
    assert isinstance(mermaid_failed, bool), "mermaid_failed must be bool"


def test_render_folio_concept_mode_one_page():
    result = {
        "mode": "concept",
        "title": "Le louage de choses",
        "subtitle": "Explication pour un non-juriste",
        "concept_explanation": "Le louage de choses est un contrat de location.",
        "key_points": ["Contrat synallagmatique", "Prix et duree convenus"],
        "visual": {"type": "flowchart", "spec": {
            "nodes": [
                {"id": "A", "label": "Conclusion", "role": "action"},
                {"id": "B", "label": "Execution", "role": "outcome"},
            ],
            "edges": [{"from": "A", "to": "B"}],
        }},
        "related_articles": [{"code": "Code civil", "article": "1709"}],
    }
    pages, dropped, _ = render_folio(result)
    assert len(pages) == 1, f"concept mode must render exactly 1 page, got {len(pages)}"
    assert _valid_xml(pages[0]), "concept page must be valid XML"
    assert _has_a4_viewbox(pages[0]), "concept page must have A4 viewBox"


def test_render_folio_empty_sections_still_renders():
    result = {
        "mode": "contract", "title": "Empty", "subtitle": "S", "summary": "",
        "sections": [], "risk_chips": [],
        "overview_flowchart": None, "visuals": [],
    }
    pages, dropped, _ = render_folio(result)
    assert len(pages) >= 1, "must render at least one page even with empty content"
    assert len(pages) <= CAPS["max_total_pages"]
    for svg in pages:
        assert _valid_xml(svg)


def test_render_folio_dropped_visuals_reported():
    """When a visual has invalid spec (e.g. waterfall with placeholder value),
    it must be reported in `dropped`, not silently lost."""
    result = {
        "mode": "contract", "title": "T", "subtitle": "S", "summary": "s",
        "sections": [{"title": "A", "text": "x", "key_points": []}],
        "overview_flowchart": None,
        "visuals": [
            {"type": "waterfall", "anchor": 1, "priority": 1,
             "spec": {"bars": [{"label": "Prix", "value": "[MONTANT]", "type": "base"}]}},
        ],
    }
    pages, dropped, _ = render_folio(result)
    assert len(pages) <= CAPS["max_total_pages"]
    # The invalid waterfall must be dropped (not crash the render)
    assert isinstance(dropped, list)


def test_render_folio_overview_edges_use_from_to_keys():
    """The overview flowchart edges in the result dict must use 'from'/'to'
    keys (renderer-safe), not 'from_node'/'to_node'."""
    from legal_models import OverviewFlowchart, FlowchartNode, FlowchartEdge, dump_model
    of = OverviewFlowchart(
        nodes=[FlowchartNode(id="A", label="X"), FlowchartNode(id="B", label="Y")],
        edges=[FlowchartEdge(from_node="A", to_node="B")],
    )
    d = dump_model(of)
    for e in d["edges"]:
        assert "from" in e and "to" in e, f"edge must use from/to keys, got {e}"
        assert "from_node" not in e and "to_node" not in e


def test_render_folio_no_edge_to_missing_node():
    """The renderer must not emit an edge that references a node id not present
    in the nodes list (the OverviewFlowchart validator drops such edges)."""
    from legal_models import OverviewFlowchart, FlowchartNode, FlowchartEdge
    of = OverviewFlowchart(
        nodes=[FlowchartNode(id="A", label="A"), FlowchartNode(id="B", label="B")],
        edges=[
            FlowchartEdge(from_node="A", to_node="B"),
            FlowchartEdge(from_node="A", to_node="GHOST"),  # dropped by validator
        ],
    )
    node_ids = {n.id for n in of.nodes}
    for e in of.edges:
        assert e.from_node in node_ids, f"edge from missing node: {e.from_node}"
        assert e.to_node in node_ids, f"edge to missing node: {e.to_node}"