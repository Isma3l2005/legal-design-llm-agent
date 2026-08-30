"""Unit tests for the procedure (decision-tree) mode.

Covers legal_models.ProcedureAnalysis/ProcedureNode validation and the
phase1_pipeline.refusal_result coverage-gate fallback.
"""
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from legal_models import ProcedureAnalysis
import phase1_pipeline


def _valid_tree():
    return ProcedureAnalysis(
        title="Publication d'une information privilégiée",
        nodes=[
            {"id": "Q1", "label": "L'info est-elle déjà publique ?", "kind": "question"},
            {"id": "O1", "label": "Interdiction de divulguer", "kind": "outcome",
             "outcome": "prohibition",
             "citations": [{"code": "Règlement (UE) 596/2014 (MAR)", "article": "10",
                            "exact_quote_from_context": "extrait exact"}]},
            {"id": "O2", "label": "Droit de différer", "kind": "outcome",
             "outcome": "right",
             "citations": [{"code": "Règlement (UE) 596/2014 (MAR)", "article": "17"}]},
        ],
        edges=[
            {"from": "Q1", "to": "O1", "label": "Oui"},
            {"from": "Q1", "to": "O2", "label": "Non"},
        ],
    )


# ── validation ─────────────────────────────────────────────────────────────
def test_valid_minimal_tree_validates():
    model = _valid_tree()
    assert model.mode == "procedure"
    assert len(model.nodes) == 3
    assert len(model.edges) == 2


def test_no_outcome_node_raises():
    with pytest.raises(ValidationError):
        ProcedureAnalysis(
            title="T",
            nodes=[{"id": "Q1", "label": "q", "kind": "question"}],
            edges=[],
        )


def test_outcomes_without_citations_raise():
    with pytest.raises(ValidationError):
        ProcedureAnalysis(
            title="T",
            nodes=[
                {"id": "Q1", "label": "q", "kind": "question"},
                {"id": "O1", "label": "o", "kind": "outcome",
                 "outcome": "prohibition", "citations": []},
            ],
            edges=[],
        )


def test_invalid_outcome_kind_raises():
    with pytest.raises(ValidationError):
        ProcedureAnalysis(
            title="T",
            nodes=[
                {"id": "Q1", "label": "q", "kind": "question"},
                {"id": "O1", "label": "o", "kind": "outcome",
                 "outcome": "banana",
                 "citations": [{"code": "C", "article": "1"}]},
            ],
            edges=[],
        )


def test_invalid_node_kind_raises():
    with pytest.raises(ValidationError):
        ProcedureAnalysis(
            title="T",
            nodes=[{"id": "Q1", "label": "q", "kind": "banana"}],
            edges=[],
        )


# ── truncation / cleanup ───────────────────────────────────────────────────
def test_nodes_truncated_edges_cleaned_questions_stripped_notes_capped():
    # A valid tree (one branch label per source) whose caps still bite:
    # 15 nodes truncate to 14, edges to dropped nodes are removed.
    nodes = [{"id": "Q0", "kind": "question", "label": "q",
              "citations": [{"code": "C", "article": "1"}]}]
    for i in range(1, 9):
        nodes.append({"id": f"Q{i}", "kind": "question", "label": f"q{i}"})
    for i in range(1, 7):
        nodes.append({"id": f"O{i}", "kind": "outcome", "label": f"o{i}",
                      "outcome": "obligation",
                      "citations": [{"code": "C", "article": str(i)}]})
    edges = [{"from": "Q0", "to": "Q1", "label": "Oui"},
             {"from": "Q1", "to": "Q2", "label": "Non"},
             {"from": "Q2", "to": "Q3", "label": "Oui"},
             {"from": "Q3", "to": "Q4", "label": "Non"},
             {"from": "Q4", "to": "Q5", "label": "Oui"},
             {"from": "Q5", "to": "Q6", "label": "Non"},
             {"from": "Q6", "to": "Q7", "label": "Oui"},
             {"from": "Q7", "to": "Q8", "label": "Non"},
             {"from": "Q8", "to": "O1", "label": "Non"},
             {"from": "Q8", "to": "O2", "label": "Oui"},
             {"from": "Q3", "to": "O3", "label": "Oui"},
             {"from": "Q4", "to": "O4", "label": "Non"},
             {"from": "Q5", "to": "O5", "label": "Oui"}]
    notes = ["a", "b", "c", "d", "e", "", "  ", "f"]

    model = ProcedureAnalysis(title="T", nodes=nodes, edges=edges, notes=notes)

    assert len(model.nodes) == 14, ">14 nodes truncated to 14"
    kept_ids = {n.id for n in model.nodes}
    assert all(e.from_node in kept_ids and e.to_node in kept_ids
               for e in model.edges), "edges to dropped nodes removed"
    assert len(model.edges) <= 26, "edges capped at 26"

    q0 = next(n for n in model.nodes if n.kind == "question")
    assert q0.citations == [], "question nodes get citations stripped"

    assert model.notes == ["a", "b", "c", "d"], "notes capped at 4, blanks dropped"


# ── duplicate branch labels + unreachable nodes are impossible ─────────────
def test_duplicate_branch_labels_and_orphan_nodes_dropped():
    nodes = [{"id": "Q0", "kind": "question", "label": "racine ?"},
             {"id": "Q1", "kind": "question", "label": "suivante ?"},
             {"id": "O1", "kind": "outcome", "label": "ok", "outcome": "right",
              "citations": [{"code": "C", "article": "1"}]},
             {"id": "OX", "kind": "outcome", "label": "orphelin",
              "outcome": "obligation",
              "citations": [{"code": "C", "article": "2"}]}]
    edges = [{"from": "Q0", "to": "Q1", "label": "Oui"},
             {"from": "Q1", "to": "O1", "label": "Non"},
             # model drift: a second "Oui" branch from Q0 — must not survive
             {"from": "Q0", "to": "OX", "label": "Oui"}]

    model = ProcedureAnalysis(title="T", nodes=nodes, edges=edges, notes=[])

    assert [(e.from_node, e.to_node) for e in model.edges] == \
        [("Q0", "Q1"), ("Q1", "O1")], "duplicate (source, label) edge dropped"
    assert {n.id for n in model.nodes} == {"Q0", "Q1", "O1"}, \
        "node reachable only via a dropped duplicate edge is removed"


# ── refusal_result ──────────────────────────────────────────────────────────
def test_refusal_result_procedure_shape():
    r = phase1_pipeline.refusal_result("procedure")
    assert r["grounded"] is False
    assert r["mode"] == "procedure"
    assert r["sections"] == []
    assert r["risk_chips"] == []
    assert r["visuals"] == []
    assert r["retrieved_articles"] == []


def test_refusal_result_coerces_unknown_mode_to_contract():
    r = phase1_pipeline.refusal_result("bogus")
    assert r["mode"] == "contract"


def test_procedure_prompt_exists_and_has_context_placeholder():
    assert hasattr(phase1_pipeline, "LEGAL_DESIGN_PROCEDURE_PROMPT")
    assert "{context}" in phase1_pipeline.LEGAL_DESIGN_PROCEDURE_PROMPT
