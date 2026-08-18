"""Regression tests for the deterministic SVG geometry layer.

Each test feeds a hardcoded spec (no LLM) into a _dg_* renderer and asserts on
the emitted SVG string, so a future prompt change or renderer refactor cannot
silently regress the layout. Run with: `pytest tests/test_geometry.py -v`.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from svg_renderer import (
    _page_chrome, _assemble, _dg_flowchart, _dg_decision_tree, _dg_risk,
    _dg_org, _dg_table, _dg_timeline, _label_clean, pack_visuals,
    render_folio, _dup_of_overview, CAPS,
    _dg_obligation_matrix,
    MG, CW, A4_W, P,
)

P_LAW = P["law"]  # law-colored stroke used for question nodes (B85C43)


def _texts(svg):
    """Return [(x:int, y:int, text:str), ...] for every <text> in the SVG."""
    return [(int(x), int(y), t) for x, y, t in
            re.findall(r'<text x="(\d+)" y="(\d+)"[^>]*>([^<]*)</text>', svg)]


def _rects(svg):
    """Return [(x:float, y:float, w:float, h:float), ...] for every <rect>."""
    return [(float(x), float(y), float(w), float(h)) for x, y, w, h in
            re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', svg)]


# ──────────────────────────────────────────────────────────────────────
# Bug 1: title collides with the plate label (reserve right rail + shrink font)
# ──────────────────────────────────────────────────────────────────────
def test_long_title_does_not_collide_with_plate_label():
    chrome = _page_chrome("Contrat de Cession de Titres - Analyse",
                          subtitle="S", plate_label="REVUE · page 1", page=1)
    svg = _assemble(chrome)
    ts = _texts(svg)
    # Title is uppercased for the sharp legal style
    title = [t for _, _, t in ts if "CESSION" in t or "Cession" in t]
    plate = [t for _, _, t in ts if "REVUE" in t or "R E V U E" in t]
    assert title, "title not rendered"
    assert plate, "plate label not rendered"
    # Title at left rail (x = MG), plate at right rail (x = A4_W - MG)
    title_x = [x for x, _, t in ts if "CESSION" in t or "Cession" in t][0]
    plate_x = [x for x, _, t in ts if "R E V U E" in t][0]
    assert title_x == MG
    assert plate_x == A4_W - MG
    # Long title must shrink below default 32 to fit the reserved width
    fs_match = re.search(r'font-size="(\d+)"', svg)
    assert int(fs_match.group(1)) <= 32


# ──────────────────────────────────────────────────────────────────────
# Bug 2: 4-node overview layer overflows the page width (adaptive box width)
# ──────────────────────────────────────────────────────────────────────
def test_four_node_layer_fits_within_content_width():
    spec = {"nodes": [{"id": f"N{i}", "label": f"Node{i}", "role": "outcome"} for i in range(4)],
            "edges": [{"from": "N0", "to": "N1"}, {"from": "N0", "to": "N2"}, {"from": "N0", "to": "N3"}]}
    h, svg = _dg_flowchart(spec)
    assert h > 0
    right_edges = [x + w for x, _, w, _ in _rects(svg)]
    assert max(right_edges) <= MG + CW, f"layer overflows page by {max(right_edges) - (MG + CW):.1f}px"


def test_single_node_layer_uses_full_box_width():
    spec = {"nodes": [{"id": "A", "label": "Solo", "role": "action"}], "edges": []}
    h, svg = _dg_flowchart(spec)
    rects = _rects(svg)
    # A single-node layer should use the full default BW (180), not a shrunk width
    assert rects[0][2] == 180


# ──────────────────────────────────────────────────────────────────────
# Bug 3: decision tree is a rat's nest (delegate to layered flowchart)
# ──────────────────────────────────────────────────────────────────────
def test_decision_tree_has_no_diagonal_lines():
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Conditions susp. remplies?", "role": "question"},
            {"id": "Y1", "label": "Cloture", "role": "outcome"},
            {"id": "N1", "label": "Caducite", "role": "outcome"},
            {"id": "Q2", "label": "Consentements tiers obtenus?", "role": "question"},
            {"id": "Y2", "label": "Signature acte", "role": "outcome"},
            {"id": "N2", "label": "Resiliation", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q1", "to": "Y1", "label": "Oui"},
            {"from": "Q1", "to": "N1", "label": "Non"},
            {"from": "Y1", "to": "Q2", "label": ""},
            {"from": "Q2", "to": "Y2", "label": "Oui"},
            {"from": "Q2", "to": "N2", "label": "Non"},
        ],
    }
    h, svg = _dg_decision_tree(spec)
    assert h > 0
    assert svg.count("<line x1=") == 0, "decision tree must use orthogonal paths, not diagonal lines"
    assert svg.count('<path d="M ') >= 5, "every edge should route orthogonally"


def test_decision_tree_question_nodes_get_law_border():
    spec = {"nodes": [{"id": "Q", "label": "Q?", "role": "question"},
                      {"id": "Y", "label": "Yes", "role": "outcome"}],
            "edges": [{"from": "Q", "to": "Y", "label": "Oui"}]}
    h, svg = _dg_decision_tree(spec)
    # question node should carry the law-colored stroke (B85C43)
    assert P_LAW in svg, "question node must have law-colored border"


# ──────────────────────────────────────────────────────────────────────
# Bug 4: risk matrix columns empty (group risks by level)
# ──────────────────────────────────────────────────────────────────────
def test_risk_matrix_populates_all_three_columns():
    spec = {"risks": [
        {"concept": "Garantie passif", "level": "high", "description": "plafond 100k", "deadline": "24 mois"},
        {"concept": "Earn-out", "level": "high", "description": "complement prix", "deadline": "3 ans"},
        {"concept": "Escrow", "level": "medium", "description": "retention 10%", "deadline": "18 mois"},
        {"concept": "Delai preavis", "level": "low", "description": "60 jours", "deadline": "60 j"},
    ]}
    h, svg = _dg_risk(spec)
    assert h > 0
    # Risk bullet circles should appear in 3 distinct x-ranges (3 columns)
    xs = sorted(set(float(m) for m in re.findall(r'<circle cx="([\d.]+)"', svg)))
    col0 = [x for x in xs if x < 200]
    col1 = [x for x in xs if 200 <= x < 450]
    col2 = [x for x in xs if x >= 450]
    assert col0 and col1 and col2, "all three risk columns must have at least one risk"


def test_risk_matrix_high_column_has_both_high_risks():
    spec = {"risks": [
        {"concept": "Garantie passif", "level": "high"},
        {"concept": "Earn-out", "level": "high"},
    ]}
    h, svg = _dg_risk(spec)
    # Both high risks should be in the high column (x >= 450 region)
    high_xs = [float(m) for m in re.findall(r'<circle cx="([\d.]+)"', svg)]
    assert all(x >= 450 for x in high_xs), "high risks must be in the high (right) column"


# ──────────────────────────────────────────────────────────────────────
# Bonus: flat org chart (peers, no parent key) — distinct x positions
# ──────────────────────────────────────────────────────────────────────
def test_flat_org_chart_renders_peers_at_distinct_positions():
    spec = {"entities": [
        {"id": "A", "name": "Cedant", "role": "seller"},
        {"id": "B", "name": "Cessionnaire", "role": "buyer"},
        {"id": "C", "name": "Societe Cible", "role": "target"},
        {"id": "D", "name": "Escrow Agent", "role": "escrow"},
    ]}
    h, svg = _dg_org(spec)
    assert h > 0
    # Adaptive box width: 4 peers at BW=220 would be 940px > CW, so boxes shrink.
    # Match any-width rects at y=20 with height=46 (the flat-layout signature).
    peer_xs = sorted(set(float(m) for m in
                         re.findall(r'<rect x="([\d.]+)" y="20" width="\d+" height="46"', svg)))
    assert len(peer_xs) == 4, f"4 peers must be at 4 distinct x positions, got {peer_xs}"
    # And the rightmost box must not clip off the content width
    box_rights = [float(x) + float(w) for x, w in
                  re.findall(r'<rect x="([\d.]+)" y="20" width="(\d+)" height="46"', svg)]
    assert max(box_rights) <= MG + CW, f"org chart clips off page by {max(box_rights) - (MG + CW):.1f}px"


# ──────────────────────────────────────────────────────────────────────
# Code #1: table cells truncate mid-sentence (wrap to 2 lines + ellipsis)
# ──────────────────────────────────────────────────────────────────────
def test_table_long_cell_wraps_and_ellipsis():
    spec = {"headers": ["A", "B", "C", "D"], "rows": [
        ["x", "Base sur le chiffre d affaires sur 3 ans apres cloture cession titres", "y", "z"],
    ]}
    h, svg = _dg_table(spec)
    # The overflow cell must wrap to exactly 2 lines with an ellipsis on line 2
    assert "\u2026" in svg, "overflow cell must end with ellipsis"
    # row height must be 2-line tall (40), not the old fixed 22
    row_rects = [r for r in _rects(svg) if r[1] > 0 and r[3] > 30]
    assert row_rects, "row must grow to fit 2 lines"
    assert row_rects[0][3] >= 40


def test_table_short_cell_no_ellipsis():
    spec = {"headers": ["Clause", "Prix"], "rows": [["Earn-out", "180000 euros"]]}
    h, svg = _dg_table(spec)
    assert "\u2026" not in svg, "short cells must not be ellipsized"


# ──────────────────────────────────────────────────────────────────────
# Code #2: lone checklist on empty page (pack by height, not count cap)
# ──────────────────────────────────────────────────────────────────────
def test_pack_visuals_no_count_cap():
    # 3 small visuals must fit on ONE page (old count cap of 3/page would split)
    small = [
        {"type": "checklist", "priority": 1, "spec": {"items": [{"label": "a", "checked": True}]}},
        {"type": "checklist", "priority": 2, "spec": {"items": [{"label": "b", "checked": False}]}},
        {"type": "checklist", "priority": 3, "spec": {"items": [{"label": "c", "checked": True}]}},
    ]
    pages, dropped = pack_visuals(small)
    assert len(pages) == 1, "3 small visuals must pack onto 1 page by height, not count"
    assert not dropped


# ──────────────────────────────────────────────────────────────────────
# Code #3: label sanitizer (no pipe, no newline, digit-letter split)
# ──────────────────────────────────────────────────────────────────────
def test_label_clean_strips_pipe_and_newline():
    assert "|" not in _label_clean("a|b\nc")
    assert "\n" not in _label_clean("a\nb")
    assert "\r" not in _label_clean("a\rb")


def test_label_clean_splits_digit_letter():
    # "180jours" -> "180 jours" (the renderer must not show glued runs)
    assert _label_clean("180jours").startswith("180 jours")


def test_label_clean_caps_length():
    assert len(_label_clean("x" * 100)) <= 32


def test_label_clean_none_input():
    assert _label_clean(None) == ""
    assert _label_clean("") == ""


# ──────────────────────────────────────────────────────────────────────
# Code #4: diverging middle-edge label offset off the trunk line
# ──────────────────────────────────────────────────────────────────────
def test_diverging_middle_edge_label_offset_off_trunk():
    # 3 targets from 1 source: the middle edge is vertical (sx == tx).
    # Its label must be offset off the trunk, not centered on it.
    spec = {"nodes": [
        {"id": "S", "label": "Source", "role": "action"},
        {"id": "L", "label": "Left", "role": "outcome"},
        {"id": "M", "label": "Mid", "role": "outcome"},
        {"id": "R", "label": "Right", "role": "outcome"},
    ], "edges": [
        {"from": "S", "to": "L", "label": "Left label"},
        {"from": "S", "to": "M", "label": "Mid label"},
        {"from": "S", "to": "R", "label": "Right label"},
    ]}
    h, svg = _dg_flowchart(spec)
    m = re.search(r'<text x="(\d+)" y="(\d+)"[^>]*>([^<]*Mid label[^<]*)</text>', svg)
    assert m, "middle edge label must be rendered"
    # The middle (vertical) edge label must be offset (start anchor), not centered
    assert "text-anchor" not in m.group(0) or "middle" not in m.group(0), \
        "diverging middle-edge label must be offset off trunk, not centered"


# ──────────────────────────────────────────────────────────────────────
# Code #5: timeline stagger only when captions would collide
# ──────────────────────────────────────────────────────────────────────
def test_timeline_7_milestones_no_stagger():
    # 7 milestones: step ~95, lab_w ~83, gap is enough -> no stagger (single baseline)
    spec = {"milestones": [
        {"date": f"J+{i*30}", "label": f"Jalon chronologique numero {i}", "status": "past" if i < 3 else "future"}
        for i in range(7)
    ]}
    h, svg = _dg_timeline(spec)
    assert h > 0
    # With no stagger, all captions share the same baseline (y=77 for line 1)
    caption_ys = sorted(set(int(y) for y in
                           re.findall(r'<text x="[\d.]+" y="(\d+)"[^>]*font-size="8"', svg)))
    # Should be 1 or 2 rows (1-line or 2-line wrap), but NOT staggered (no y=89+12=101)
    assert 101 not in caption_ys, f"7 milestones should not stagger, got y-rows={caption_ys}"


def test_timeline_9_milestones_stagger():
    # 9 milestones: step ~71, lab_w capped at 60 -> lab_w > step-12 -> stagger fires
    spec = {"milestones": [
        {"date": f"J+{i*30}", "label": f"Jalon chronologique numero {i}", "status": "past" if i < 3 else "future"}
        for i in range(9)
    ]}
    h, svg = _dg_timeline(spec)
    assert h > 0
    caption_ys = sorted(set(int(y) for y in
                            re.findall(r'<text x="[\d.]+" y="(\d+)"[^>]*font-size="8"', svg)))
    assert 89 in caption_ys or 101 in caption_ys, f"9 milestones should stagger, got y-rows={caption_ys}"


def test_timeline_label_width_shrinks_with_step():
    # With 8 milestones the step is ~81px; labels must wrap narrower than 130px
    spec = {"milestones": [
        {"date": f"J{i}", "label": "Mot long pour forcer le retour a la ligne extensive", "status": "future"}
        for i in range(8)
    ]}
    h, svg = _dg_timeline(spec)
    # Each caption should wrap (2 lines per milestone) - verify multi-line captions exist
    caption_ys = [int(y) for y in
                  re.findall(r'<text x="[\d.]+" y="(\d+)"[^>]*font-size="8"', svg)]
    assert len(caption_ys) > 8, "captions should wrap to multiple lines when step is narrow"


# ──────────────────────────────────────────────────────────────────────
# Issue 1: diverging edge labels at each target drop (not piled at trunk)
# ──────────────────────────────────────────────────────────────────────
def test_diverging_edge_labels_at_distinct_x():
    spec = {"nodes": [
        {"id": "S", "label": "Source", "role": "action"},
        {"id": "A", "label": "Target A", "role": "outcome"},
        {"id": "B", "label": "Target B", "role": "outcome"},
        {"id": "C", "label": "Target C", "role": "outcome"},
    ], "edges": [
        {"from": "S", "to": "A", "label": "Immediat"},
        {"from": "S", "to": "B", "label": "Parallele"},
        {"from": "S", "to": "C", "label": "Conditionnel"},
    ]}
    h, svg = _dg_flowchart(spec)
    labels = re.findall(r'<text x="(\d+)" y="\d+"[^>]*>([^<]*)</text>', svg)
    edge_labels = [(int(x), t) for x, t in labels if t in ("Immediat", "Parallele", "Conditionnel")]
    xs = [x for x, _ in edge_labels]
    assert len(set(xs)) == 3, f"3 diverging labels must be at 3 distinct x, got {xs}"


def test_converging_edge_labels_at_distinct_x():
    spec = {"nodes": [
        {"id": "A", "label": "Src A", "role": "action"},
        {"id": "B", "label": "Src B", "role": "action"},
        {"id": "T", "label": "Target", "role": "outcome"},
    ], "edges": [
        {"from": "A", "to": "T", "label": "Obtenues"},
        {"from": "B", "to": "T", "label": "Levee"},
    ]}
    h, svg = _dg_flowchart(spec)
    labels = re.findall(r'<text x="(\d+)" y="\d+"[^>]*>([^<]*)</text>', svg)
    edge_labels = [(int(x), t) for x, t in labels if t in ("Obtenues", "Levee")]
    xs = [x for x, _ in edge_labels]
    assert len(set(xs)) == 2, f"2 converging labels must be at 2 distinct x, got {xs}"


# ──────────────────────────────────────────────────────────────────────
# Issue 3: pipes must not survive into the SVG text layer
# ──────────────────────────────────────────────────────────────────────
def test_edge_label_pipe_stripped_from_svg():
    spec = {"nodes": [
        {"id": "A", "label": "X", "role": "action"},
        {"id": "B", "label": "Y", "role": "outcome"},
    ], "edges": [{"from": "A", "to": "B", "label": "Immediat | ---|---|---"}]}
    h, svg = _dg_flowchart(spec)
    # The raw pipe chars must not appear anywhere in the SVG text layer
    assert "| ---" not in svg, "pipe garbage survived into SVG text layer"
    assert "---|" not in svg, "markdown separator survived into SVG text layer"


# ──────────────────────────────────────────────────────────────────────
# Code #1 (this round): org chart 4th entity clipped (adaptive box width)
# ──────────────────────────────────────────────────────────────────────
def test_org_chart_4_entities_fit_within_content_width():
    spec = {"entities": [
        {"id": "A", "name": "Cedant", "role": "seller"},
        {"id": "B", "name": "Cessionnaire", "role": "buyer"},
        {"id": "C", "name": "Societe Cible", "role": "target"},
        {"id": "D", "name": "Compte sequestre", "role": "escrow"},
    ]}
    h, svg = _dg_org(spec)
    box_rights = [float(x) + float(w) for x, w in
                  re.findall(r'<rect x="([\d.]+)" y="20" width="(\d+)" height="46"', svg)]
    assert max(box_rights) <= MG + CW, f"4th entity clips off page by {max(box_rights) - (MG + CW):.1f}px"


def test_org_chart_2_entities_use_full_box_width():
    spec = {"entities": [
        {"id": "A", "name": "Buyer", "role": "buyer"},
        {"id": "B", "name": "Seller", "role": "seller"},
    ]}
    h, svg = _dg_org(spec)
    widths = [int(w) for w in re.findall(r'<rect x="[\d.]+" y="20" width="(\d+)" height="46"', svg)]
    # 2 entities at BW=220 + 20 gap = 460 < 690, so boxes keep full width
    assert all(w == 220 for w in widths), f"2 entities should use full BW=220, got {widths}"


# ──────────────────────────────────────────────────────────────────────
# Code #2 (this round): footnote clipped at right margin (wrap to 2 lines)
# ──────────────────────────────────────────────────────────────────────
def test_footnote_wraps_and_does_not_clip():
    """Footnote is now passed as an argument to _page_chrome (no string surgery)."""
    long_note = ("Sections omises : Confidentialite, Resolution, Litige, Loi applicable · "
                 "Visuels omis : timeline, table, risk_matrix, org_chart — "
                 "consultables dans la version interactive.")
    chrome = _page_chrome("T", "S", plate_label="X", page=1, total=2, footnote_text=long_note)
    svg = _assemble(chrome)
    note_texts = re.findall(r'<text x="' + str(MG) + r'" y="(99\d|100\d)"[^>]*font-size="10"[^>]*font-style="italic">([^<]*)</text>', svg)
    assert len(note_texts) >= 2, f"footnote must wrap to >= 2 lines, got {len(note_texts)}"
    # Each line is explicitly truncated (max 150 chars per _page_chrome)
    for _, t in note_texts:
        assert len(t) <= 150, f"footnote line too long (clips): {len(t)} chars"


# ──────────────────────────────────────────────────────────────────────
# Polish #5: empty risk column renders muted header (new minimalist palette)
# ──────────────────────────────────────────────────────────────────────
def test_empty_risk_column_muted_header():
    spec = {"risks": [
        {"concept": "Garantie passif", "level": "high", "description": "plafond", "deadline": "24 mois"},
        {"concept": "Earn-out", "level": "high", "description": "complement", "deadline": "3 ans"},
    ]}
    h, svg = _dg_risk(spec)
    # The "Faible" (low) column is empty -> header uses P["rule"] fill (new palette: #E6E7EB)
    # and NOT the navy P["law"] (#1F3A5F)
    assert P["rule"] in svg, "empty column header should use muted rule fill"
    # High-risk column should still carry the deep navy tone
    assert P["law"] in svg or P["bad"] in svg, "high-risk column must carry an accent tone"


# ──────────────────────────────────────────────────────────────────────
# Fix #1: review_pages cap matches the total-page governor (2 review + 1 overview + 2 visuals = 5 max)
# ──────────────────────────────────────────────────────────────────────
def test_review_pages_cap_is_2():
    assert CAPS["review_pages"] == 2, "review_pages cap must be 2 so total pages fit in max_total_pages=5"
    assert CAPS["visual_pages"] == 2
    assert CAPS["max_total_pages"] == 5


# ──────────────────────────────────────────────────────────────────────
# Fix #2 (run 9): dedupe overview-duplicate visual in render_folio
# ──────────────────────────────────────────────────────────────────────
def test_dup_of_overview_detects_flowchart_copy():
    overview = {"nodes": [{"id": "A", "label": "Signature", "role": "action"},
                          {"id": "B", "label": "Cloture", "role": "outcome"}],
                "edges": [{"from": "A", "to": "B"}]}
    dup_visual = {"type": "flowchart", "spec": {"nodes": [{"id": "A", "label": "Signature", "role": "action"},
                                                          {"id": "B", "label": "Cloture", "role": "outcome"}],
                                                "edges": [{"from": "A", "to": "B"}]}}
    assert _dup_of_overview(dup_visual, overview), "exact copy should be detected as duplicate"


def test_dup_of_overview_ignores_other_types():
    overview = {"nodes": [{"id": "A", "label": "X", "role": "action"}], "edges": []}
    timeline = {"type": "timeline", "spec": {"milestones": [{"date": "J0", "label": "X", "status": "past"}]}}
    assert not _dup_of_overview(timeline, overview), "timeline should not be detected as flowchart dup"


def test_dup_of_overview_threshold():
    # 60%+ overlap = dup, less = not
    overview = {"nodes": [{"id": str(i), "label": f"Node{i}", "role": "action"} for i in range(5)],
                "edges": []}
    mostly_same = {"type": "flowchart", "spec": {"nodes": [{"id": str(i), "label": f"Node{i}", "role": "action"} for i in range(4)] + [{"id": "9", "label": "Different", "role": "action"}],
                                                 "edges": []}}
    assert _dup_of_overview(mostly_same, overview), "80% overlap should be detected as dup"


def test_render_folio_dedupes_overview_visual():
    overview = {"nodes": [{"id": "A", "label": "Signature", "role": "action"},
                          {"id": "B", "label": "Cloture", "role": "outcome"}],
                "edges": [{"from": "A", "to": "B"}]}
    dup = {"type": "flowchart", "anchor": 1, "priority": 1, "why": "dup",
           "spec": {"nodes": [{"id": "A", "label": "Signature", "role": "action"},
                              {"id": "B", "label": "Cloture", "role": "outcome"}],
                    "edges": [{"from": "A", "to": "B"}]}}
    timeline = {"type": "timeline", "anchor": 2, "priority": 2, "why": "real",
                "spec": {"milestones": [{"date": "J0", "label": "Sig", "status": "past"}]}}
    result = {"mode": "contract", "title": "T", "subtitle": "S", "summary": "s",
              "sections": [{"title": "A", "text": "x", "key_points": []}],
              "overview_flowchart": overview,
              "visuals": [dup, timeline]}
    pages, dropped, _ = render_folio(result)
    # The duplicate flowchart should NOT appear on a visuals page
    vis_pages = [p for p in pages if "ANNEXES" in p]
    if vis_pages:
        # The timeline (J0) should be present, the flowchart-dup should not add a 2nd page
        assert "J0" in vis_pages[0], "timeline should be on the visuals page"
        assert len(vis_pages) == 1, "duplicate flowchart should not get its own page"


# ──────────────────────────────────────────────────────────────────────
# Fix #4 (run 9): timeline allows 10 milestones (was capped at 8)
# ──────────────────────────────────────────────────────────────────────
def test_timeline_10_milestones_all_render():
    spec = {"milestones": [
        {"date": f"J+{i*30}", "label": f"Jalon {i}", "status": "past" if i < 3 else "future"}
        for i in range(10)
    ]}
    h, svg = _dg_timeline(spec)
    assert h > 0
    # The 10th milestone must render (was silently dropped at cap 8)
    assert "Jalon 9" in svg, "10th milestone must not be silently dropped"


def test_timeline_10_milestones_forced_stagger():
    spec = {"milestones": [
        {"date": f"J+{i*30}", "label": f"Jalon {i}", "status": "future"}
        for i in range(10)
    ]}
    h, svg = _dg_timeline(spec)
    caption_ys = sorted(set(int(y) for y in
                            re.findall(r'<text x="[\d.]+" y="(\d+)"[^>]*font-size="8"', svg)))
    assert 89 in caption_ys, f"10 milestones must force stagger, got {caption_ys}"

# ──────────────────────────────────────────────────────────────────────
# Obligation Matrix (ISO 24495 / CLM) — paper "From Clause to Canvas"
# ──────────────────────────────────────────────────────────────────────
def test_obligation_matrix_renders_all_columns():
    spec = {"obligations": [
        {"obligor": "Vendeur", "obligee": "Acheteur",
         "duty": "Garantie de passif - plafond 100k EUR",
         "deadline": "24 mois", "status": "done"},
        {"obligor": "Acheteur", "obligee": "Vendeur",
         "duty": "Paiement du prix - versement initial",
         "deadline": "Cloture + 3 jours", "status": "pending"},
        {"obligor": "Vendeur", "obligee": "Acheteur",
         "duty": "Remise des comptes certifies",
         "deadline": "Cloture", "status": "overdue"},
    ]}
    h, svg = _dg_obligation_matrix(spec)
    assert h > 0
    # Obligor / obligee / duty / deadline must all be present
    for tok in ("Vendeur", "Acheteur", "Garantie", "Garantie de passif", "24 mois", "OVERDUE", "PENDING"):
        assert tok in svg, f"missing token {tok!r}"
    # Status is color-encoded with one dot per row (done/pending/overdue)
    assert svg.count("<circle") == 3, "one status dot per obligation row"
    # No content clips off the page width
    right_edges = [x + w for x, _, w, _ in _rects(svg)]
    assert max(right_edges) <= MG + CW, f"obligation matrix clips off page by {max(right_edges) - (MG + CW):.1f}px"
    # Text must also stay within the page: the column widths must sum to CW,
    # otherwise the duty/deadline/status text is drawn past the right margin
    # (the rects above are always CW-wide, so they never catch this).
    text_xs = [x for x, _, _ in _texts(svg)]
    assert max(text_xs) <= MG + CW, \
        f"obligation matrix text overflows page by {max(text_xs) - (MG + CW):.1f}px"


def test_obligation_matrix_renders_through_render_folio():
    spec = {"obligations": [
        {"obligor": "V", "obligee": "A", "duty": "Duty 1", "deadline": "J0", "status": "pending"},
    ]}
    result = {"mode": "contract", "title": "T", "subtitle": "S", "summary": "s",
              "sections": [{"title": "A", "text": "x", "key_points": []}],
              "overview_flowchart": None,
              "visuals": [{"type": "obligation_matrix", "anchor": 1, "priority": 1,
                           "why": "suivi obligations", "spec": spec}]}
    pages, dropped, _ = render_folio(result)
    assert len(pages) <= CAPS["max_total_pages"]
    assert not dropped, "valid obligation matrix must not be dropped"
    vis = [p for p in pages if "ANNEXES" in p or "VISUAL" in p]
    assert vis, "obligation matrix should appear on a visuals page"
    assert "Duty 1" in vis[0], "obligation duty must render on the visuals page"
