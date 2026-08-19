"""Regression tests for the merged 18-type visual taxonomy.

Ensures the SVG/PDF renderer, the HTML renderer, and the Pydantic model all
accept the SAME set of visual types, so a visual valid in one deliverable is
never silently dropped in the other. This is the invariant the diagram-design
integration must preserve.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The merged taxonomy: 9 legal-specific types (incl. obligation_matrix) +
# 9 diagram-design types (tree, layers, pyramid, quadrant, state, process,
# swimlane, gantt, nested).
MERGED_TYPES = {
    "flowchart", "timeline", "risk_matrix", "table", "org_chart",
    "decision_tree", "checklist", "waterfall", "obligation_matrix",
    "tree", "layers", "pyramid", "quadrant", "state", "process",
    "swimlane", "gantt", "nested",
}


def test_svg_registry_has_all_merged_types():
    from svg_renderer import DIAGRAM_REGISTRY
    missing = MERGED_TYPES - set(DIAGRAM_REGISTRY)
    assert not missing, f"svg_renderer missing types: {sorted(missing)}"


def test_html_registry_has_all_merged_types():
    from html_diagrams_2 import _REGISTRY
    missing = MERGED_TYPES - set(_REGISTRY)
    assert not missing, f"html_diagrams_2 missing types: {sorted(missing)}"


def test_legal_models_accepts_all_merged_types():
    from legal_models import ContractSynthesis, VisualSpec
    for t in sorted(MERGED_TYPES):
        syn = ContractSynthesis(
            title="T", summary="s",
            sections=[{"title": "A", "text": "x"}],
            visuals=[VisualSpec(type=t, spec={})],
        )
        assert syn.visuals[0].type == t, f"legal_models rejected type {t!r}"


def test_new_diagram_renderers_produce_svg():
    from svg_renderer import (
        _dg_tree, _dg_layers, _dg_pyramid, _dg_quadrant,
        _dg_state, _dg_process, _dg_swimlane, _dg_gantt, _dg_nested,
    )
    specs = {
        "tree": {"nodes": [{"id": "a", "label": "Root"},
                           {"id": "b", "label": "Child", "parent": "a"}]},
        "layers": {"layers": [{"label": "L1"}, {"label": "L2"}]},
        "pyramid": {"levels": [{"label": "Top"}, {"label": "Bottom"}]},
        "quadrant": {"quadrants": [{"label": "Q1"}, {"label": "Q2"},
                                   {"label": "Q3"}, {"label": "Q4"}]},
        "state": {"states": [{"id": "s1", "label": "Draft"},
                             {"id": "s2", "label": "Signed"}],
                  "transitions": [{"from": "s1", "to": "s2"}]},
        "process": {"steps": [{"label": "Step 1"}, {"label": "Step 2"}]},
        "swimlane": {"lanes": [{"name": "Buyer", "steps": [{"label": "Pay"}]}]},
        "gantt": {"tasks": [{"label": "Task 1", "start": 0, "duration": 3}]},
        "nested": {"groups": [{"label": "Group", "items": [{"label": "Item"}]}]},
    }
    fns = {
        "tree": _dg_tree, "layers": _dg_layers, "pyramid": _dg_pyramid,
        "quadrant": _dg_quadrant, "state": _dg_state, "process": _dg_process,
        "swimlane": _dg_swimlane, "gantt": _dg_gantt, "nested": _dg_nested,
    }
    for t, spec in specs.items():
        h, svg = fns[t](spec)
        assert h > 0, f"{t} returned height 0"
        assert svg, f"{t} returned empty SVG"


def test_render_folio_renders_new_types_through_probe():
    """A new-type visual must survive _probe and render on a visuals page."""
    from svg_renderer import render_folio, CAPS
    for t, spec in [
        ("tree", {"nodes": [{"id": "a", "label": "Root"},
                            {"id": "b", "label": "Child", "parent": "a"}]}),
        ("layers", {"layers": [{"label": "L1"}, {"label": "L2"}]}),
        ("pyramid", {"levels": [{"label": "Top"}, {"label": "Bottom"}]}),
        ("quadrant", {"quadrants": [{"label": "Q1"}, {"label": "Q2"},
                                    {"label": "Q3"}, {"label": "Q4"}]}),
        ("state", {"states": [{"id": "s1", "label": "Draft"},
                              {"id": "s2", "label": "Signed"}],
                   "transitions": [{"from": "s1", "to": "s2"}]}),
        ("process", {"steps": [{"label": "Step 1"}, {"label": "Step 2"}]}),
        ("swimlane", {"lanes": [{"name": "Buyer", "steps": [{"label": "Pay"}]}]}),
        ("gantt", {"tasks": [{"label": "Task 1", "start": 0, "duration": 3},
                             {"label": "Task 2", "start": 3, "duration": 4}]}),
        ("nested", {"groups": [{"label": "Group", "items": [{"label": "Item"}]}]}),
    ]:
        result = {
            "mode": "contract", "title": "T", "subtitle": "S", "summary": "s",
            "sections": [{"title": "A", "text": "x", "key_points": []}],
            "overview_flowchart": None,
            "visuals": [{"type": t, "anchor": 1, "priority": 1, "spec": spec}],
        }
        pages, dropped, _ = render_folio(result)
        assert len(pages) <= CAPS["max_total_pages"]
        assert not dropped, f"type {t!r} was dropped by the governor"


def test_html_org_chart_flat_renders_all_parties():
    """A flat org chart (parallel parties, no parent) must render EVERY party,
    not just the first root. Regression for the _org -> _tree delegation bug."""
    from html_diagrams_2 import _org
    spec = {"entities": [
        {"id": "1", "name": "Buyer", "role": "buyer"},
        {"id": "2", "name": "Seller", "role": "seller"},
        {"id": "3", "name": "Target", "role": "target"},
        {"id": "4", "name": "Escrow", "role": "escrow"},
    ]}
    svg = _org(spec, "test")
    assert svg, "org chart must render"
    for name in ("Buyer", "Seller", "Target", "Escrow"):
        assert name in svg, f"party {name!r} missing from flat org chart"
