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
    # Only the high bucket exists: one full-width column, count in the header,
    # both risks land in it.
    assert "Élevé (2)" in svg, "header must carry the risk count"
    high_xs = [float(m) for m in re.findall(r'<circle cx="([\d.]+)"', svg)]
    assert len(high_xs) == 2 and all(x < 200 for x in high_xs), \
        "with a single bucket, both high risks must sit in the first column"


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
    labels = re.findall(r'<text x="(\d+)" y="(\d+)"[^>]*'
                        r'text-anchor="(\w+)"[^>]*>([^<]*)</text>', svg)
    edge_labels = [(int(x), int(y), a, t) for x, y, a, t in labels
                   if t in ("Immediat", "Parallele", "Conditionnel")]
    assert len(edge_labels) == 3, "all three fan-out labels must render"

    def _rect(x, y, anchor, t):
        w = 6 * len(t) + 8
        x0 = {"start": x, "end": x - w, "middle": x - w / 2}[anchor]
        return (x0, y - 12, x0 + w, y + 2)

    rects = [(t, _rect(x, y, a, t)) for x, y, a, t in edge_labels]
    # no two label texts may overlap — stacked forks must be staggered clear
    for i, (t1, r1) in enumerate(rects):
        for t2, r2 in rects[i + 1:]:
            overlap = not (r1[2] <= r2[0] or r2[2] <= r1[0]
                           or r1[3] <= r2[1] or r2[3] <= r1[1])
            assert not overlap, f"labels {t1!r} and {t2!r} overlap"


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
# Empty buckets are not drawn at all: no dead column, no placeholder header
# ──────────────────────────────────────────────────────────────────────
def test_empty_risk_column_is_not_drawn():
    spec = {"risks": [
        {"concept": "Garantie passif", "level": "high", "description": "plafond", "deadline": "24 mois"},
        {"concept": "Earn-out", "level": "high", "description": "complement", "deadline": "3 ans"},
    ]}
    h, svg = _dg_risk(spec)
    assert "Faible" not in svg, "empty low bucket must not render a header"
    assert "Modéré" not in svg, "empty medium bucket must not render a header"
    assert "Élevé (2)" in svg, "populated bucket renders with its count"


def test_risk_matrix_deadline_not_duplicated_when_in_description():
    spec = {"risks": [
        {"concept": "Conditions suspensives", "level": "medium",
         "description": "Réalisation sous 180 jours", "deadline": "180 jours"},
    ]}
    h, svg = _dg_risk(spec)
    # Deadline already stated in the description must not repeat as a stray line
    assert svg.count("180 jours") == 1, f"deadline rendered twice: {svg.count('180 jours')}"


# ──────────────────────────────────────────────────────────────────────
# Fix #1: the page budget must always fit the total-page governor.
# 2026-08-30: budget re-split to review(3) + overview(1) + visuals(1) = 5 —
# content outranks decoration (a 7-section folio dropped 4 sections while
# diagrams kept 2 pages). The invariant under test: the split still fits.
# ──────────────────────────────────────────────────────────────────────
def test_page_budget_fits_total_governor():
    assert CAPS["review_pages"] == 3, "review_pages cap must be 3 (content first)"
    assert CAPS["visual_pages"] == 1
    assert CAPS["max_total_pages"] == 5
    # The renderer's live budget computation must respect the governor in
    # BOTH overview configurations.
    assert CAPS["review_pages"] + 1 + CAPS["visual_pages"] <= CAPS["max_total_pages"]
    assert CAPS["review_pages"] + 0 + 2 <= CAPS["max_total_pages"]  # no-overview case gets the freed page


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


# ──────────────────────────────────────────────────────────────────────
# New renderer behaviour: slack distribution, chip meta, legal basis strip
# ──────────────────────────────────────────────────────────────────────
def test_risk_chips_show_level_and_deadline():
    from svg_renderer import _draw_risk_chips
    h, els = _draw_risk_chips(
        [{"label": "Clause pénale", "level": "high", "deadline": "3 ans"}],
        0, lang="fr")
    svg = "".join(els)
    assert "Élevé · 3 ans" in svg, "chip meta tag must carry level + deadline"


def test_reference_articles_strip_rendered_and_deduped():
    from svg_renderer import _draw_reference_articles
    arts = [
        {"code": "Code civil", "article": "1709", "text": "Le louage des choses est un contrat."},
        {"code": "Code civil", "article": "1709", "text": "dup"},
    ]
    h, svg = _draw_reference_articles(arts, lang="fr")
    assert h > 0
    assert svg.count("art. 1709") == 1, "duplicates must be deduped"
    assert "Fondements juridiques" in svg


def test_render_folio_surfaces_reference_articles():
    import svg_renderer
    result = {
        "mode": "contract", "title": "Contrat", "subtitle": "s",
        "summary": "Résumé.",
        "sections": [{"title": "Objet", "text": "x", "key_points": []}],
        "overview_flowchart": None, "visuals": [],
        "retrieved_articles": [
            {"code": "Code civil", "article": "1240",
             "text": "Tout fait quelconque de l'homme..."},
        ],
    }
    pages, _, _ = svg_renderer.render_folio(result)
    joined = "".join(pages)
    assert "Fondements juridiques" in joined
    assert "art. 1240" in joined


def test_natural_flow_layout_no_stretch():
    """P5, user verdict on the stretched-gap composition ("que les
    paragraphes soient les uns après les autres, selon leur nombre et leur
    taille, SANS override"): blocks flow top-aligned with a FIXED gap —
    leftover space stays at the bottom like a typesetter would leave it."""
    import svg_renderer
    result = {
        "mode": "contract", "title": "Contrat", "subtitle": "s",
        "summary": "Résumé court.",
        "sections": [{"title": "Objet", "text": "x", "key_points": []}],
        "overview_flowchart": None, "visuals": [],
    }
    pages, _, _ = svg_renderer.render_folio(result)
    ys = [float(y) for y in re.findall(r'transform="translate\(0,(\d+)\)"', pages[0])]
    assert ys and ys[0] == svg_renderer.USABLE_Y_TOP, \
        "first block sits at the top of the content zone (no top gap)"
    # second block: exactly first height + BLOCK_GAP — no stretch
    assert abs(ys[1] - (ys[0] + 90 + svg_renderer.BLOCK_GAP)) <= 1, \
        f"natural flow violated: {ys}"


def test_overview_scales_up_small_graph():
    import svg_renderer
    result = {
        "mode": "contract", "title": "Contrat", "subtitle": "s",
        "summary": "Résumé.",
        "sections": [{"title": "Objet", "text": "x", "key_points": []}],
        "overview_flowchart": {
            "nodes": [{"id": "A", "label": "Signature", "role": "action"},
                      {"id": "B", "label": "Clôture", "role": "action"}],
            "edges": [{"from": "A", "to": "B"}],
        },
        "visuals": [],
    }
    pages, _, _ = svg_renderer.render_folio(result)
    ov = next(pg for pg in pages if "ENSEMBLE" in pg)  # apostrophe is entity-escaped
    scales = [float(s) for s in re.findall(r'scale\(([\d.]+)\)', ov)]
    assert scales and max(scales) > 1.0, "small overview graph must be scaled up to fill the page"


# ──────────────────────────────────────────────────────────────────────
# Code #2: titles truncated mid-word ("…COMMERCIAL…") and kept dangling
# stopwords ("…DU CONTRAT POUR …") — cut at a word boundary instead
# ──────────────────────────────────────────────────────────────────────
def test_truncate_breaks_at_word_boundary():
    from svg_renderer import _truncate
    out = _truncate("Rupture brutale d'une relation commerciale établie", 30)
    assert out.endswith("…"), out
    kept = out.rstrip("…").lower().split()
    assert kept, out
    stopwords = {"de", "du", "des", "la", "le", "les", "et", "ou", "pour",
                 "d", "l", "au", "aux"}
    assert kept[-1] not in stopwords, f"dangling stopword kept: {out!r}"
    # no word is sliced in half: every kept token exists in the source
    src = {"rupture", "brutale", "d'une", "relation"}
    assert set(kept) <= src, f"mid-word cut: {out!r}"


def test_truncate_keeps_single_long_word_and_short_strings():
    from svg_renderer import _truncate
    # a single overlong word still gets the hard cut (no space to break on)
    assert _truncate("Supercalifragilisticexpialidocious", 12) == "Supercalifr…"
    # under the cap: untouched
    assert _truncate("De la", 40) == "De la"


def test_title_wrap_overflow_strips_dangling_stopword():
    """The wrap-overflow path (second title line dropped) must not leave a
    dangling preposition: 'RÉSOLUTION … DU CONTRAT POUR …' reads broken."""
    result = {
        "mode": "procedure",
        "title": "Résolution unilatérale du contrat pour inexécution suffisamment grave",
        "question": "Une question ?",
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "kind": "question"},
            {"id": "O1", "label": "Droit de résoudre", "kind": "outcome", "outcome": "right"},
        ],
        "edges": [{"from": "Q1", "to": "O1", "label": "Oui"}],
    }
    pages, _, _ = render_folio(result)
    titles = [t for _, _, t in _texts(pages[0])
              if t.startswith("RÉSOLUTION")]
    assert titles, "title must render"
    assert not titles[0].rstrip("… ").endswith("POUR"), \
        f"dangling stopword on wrapped title: {titles[0]!r}"


def test_long_procedure_title_wraps_to_two_full_lines():
    """A deliverable title that cannot fit one line must wrap to TWO full
    lines — truncating the subject of a legal page ('PUBLICATION D'UNE
    INFORMATION …') reads as a rendering bug to the lawyer."""
    result = {
        "mode": "procedure",
        "title": "Publication d'une information privilégiée relative à des discussions de fusion",
        "question": "Une question ?",
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "kind": "question"},
            {"id": "O1", "label": "Droit de différer", "kind": "outcome", "outcome": "right"},
        ],
        "edges": [{"from": "Q1", "to": "O1", "label": "Oui"}],
    }
    pages, _, _ = render_folio(result)
    texts = [t for _, _, t in _texts(pages[0])]
    titles = [t for t in texts
              if t.startswith("PUBLICATION") or t.endswith("FUSION")]
    assert len(titles) == 2, \
        f"long title must render as two full lines, got {titles}"
    joined = " ".join(titles)
    assert "FUSION" in joined, f"second title line lost: {titles}"
    assert "…" not in joined, f"title still truncated: {titles}"


# ──────────────────────────────────────────────────────────────────────
# Code #3: slate gray ("pas d'obligation") read as the navy of obligations
# at border weight 2 — no_obligation borders must be dashed (nodes AND
# legend swatch) so the legal effect is readable at a glance
# ──────────────────────────────────────────────────────────────────────
def test_procedure_no_obligation_dashed_obligation_solid():
    result = {
        "mode": "procedure", "title": "Test procedure",
        "question": "Une question de responsabilité ?",
        "nodes": [
            {"id": "Q1", "label": "La relation est-elle établie ?", "kind": "question"},
            {"id": "O1", "label": "Responsabilité engagée", "kind": "outcome", "outcome": "obligation"},
            {"id": "O2", "label": "Pas de responsabilité", "kind": "outcome", "outcome": "no_obligation"},
        ],
        "edges": [
            {"from": "Q1", "to": "O1", "label": "Oui"},
            {"from": "Q1", "to": "O2", "label": "Non"},
        ],
    }
    pages, _, _ = render_folio(result)
    page = pages[0]
    dashed = re.findall(r'<rect[^>]*stroke="#5A6472"[^>]*/>', page)
    assert len(dashed) >= 2, "no_obligation node + legend swatch must render"
    assert all('stroke-dasharray="6 4"' in r for r in dashed), \
        "every no_obligation rect (node + legend) must be dashed"
    solid_navy = [r for r in re.findall(r'<rect[^>]*stroke="#1F3A5F" stroke-width="2"[^>]*/>', page)
                  if "stroke-dasharray" not in r]
    assert solid_navy, "obligation node must stay solid navy"


# ──────────────────────────────────────────────────────────────────────
# Code #4: leaf outcomes got barycenter 0 in the up-sweep, so they floated
# left of their layer and CROSSED real edges — on the résolution tree the
# Q3--Non edge visually pointed at Q5's prohibition box and vice versa
# ──────────────────────────────────────────────────────────────────────
def test_decision_tree_sibling_edges_do_not_cross():
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "role": "question"},
            {"id": "Q2", "label": "Clause précise ?", "role": "question"},
            {"id": "Q3", "label": "Dispense de mise en demeure ?", "role": "question"},
            {"id": "Q5", "label": "Inexécution grave ?", "role": "question"},
            {"id": "Q4", "label": "Mise en demeure faite ?", "role": "question"},
            {"id": "Q6", "label": "Urgence ?", "role": "question"},
            {"id": "O1", "label": "Droit de résoudre sans mise en demeure", "role": "outcome"},
            {"id": "O4", "label": "Pas de droit de résoudre (pas grave)", "role": "outcome"},
            {"id": "O2", "label": "Droit après mise en demeure", "role": "outcome"},
            {"id": "O3", "label": "Pas de droit (mise en demeure requise)", "role": "outcome"},
            {"id": "O5", "label": "Droit par notification", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q1", "to": "Q2"}, {"from": "Q1", "to": "Q5"},
            {"from": "Q2", "to": "Q3"}, {"from": "Q2", "to": "Q5"},
            {"from": "Q3", "to": "O1"}, {"from": "Q3", "to": "Q4"},
            {"from": "Q4", "to": "O2"}, {"from": "Q4", "to": "O3"},
            {"from": "Q5", "to": "Q6"}, {"from": "Q5", "to": "O4"},
            {"from": "Q6", "to": "O5"},
        ],
        "_auto_height": True,
    }
    _, svg = _dg_flowchart(spec)
    # x position of each box, keyed by the first line of its label
    xs = {}
    for m in re.finditer(
            r'<text x="([\d.]+)" y="[\d.]+"[^>]*>'
            r'([^<]*)</text>', svg):
        x, t = float(m.group(1)), m.group(2)
        xs.setdefault(t, x)
    assert xs, "tree labels must render"
    # Q3 (left parent) feeds Q4; Q5 (right parent) feeds O4. No crossing:
    # Q4 must sit LEFT of O4. (The bug rendered O4 left of Q4.) Labels are
    # wrapped, so key on the first line of each.
    # wrap-model dependent first lines: key by prefix, not by exact line
    o4_x = next(x for k, x in xs.items() if k.startswith("Pas de droit de"))
    q4_x = next(x for k, x in xs.items() if k.startswith("Mise en demeure"))
    assert q4_x < o4_x, \
        "sibling edges cross: children order must follow parent order"


# ──────────────────────────────────────────────────────────────────────
# Code #5, revised: two edges converging into the same target with the same
# label ("Non" from two parents). The old rule — draw the label once, at the
# FIRST fork — left the second fork's branch completely unlabeled: a lawyer
# reading Q2's fork saw a bare line and had to guess it was the Non. The
# contract is now: EVERY branch carries its own label at its own fork, and
# the two labels sit apart (each on its own branch's exclusive segment).
# ──────────────────────────────────────────────────────────────────────
def test_converging_same_label_edges_label_every_fork():
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "role": "question"},
            {"id": "Q2", "label": "Clause précise ?", "role": "question"},
            {"id": "Q5", "label": "Inexécution grave ?", "role": "question"},
            {"id": "O1", "label": "Droit de résoudre", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q1", "to": "Q2", "label": "Oui"},
            {"from": "Q1", "to": "Q5", "label": "Non"},
            {"from": "Q2", "to": "Q5", "label": "Non"},
            {"from": "Q2", "to": "O1", "label": "Oui"},
        ],
    }
    _, svg = _dg_flowchart(spec)
    labels = [(float(x), float(y)) for x, y, t in _texts(svg) if t == "Non"]
    assert len(labels) == 2, \
        f"every fork's branch must carry its own label, got {len(labels)} 'Non'"
    (x1, y1), (x2, y2) = labels
    assert (x1, y1) != (x2, y2), "the two forks' labels must not stack"


def test_fork_labels_are_separated_in_x_or_y():
    """At a two-branch fork the Oui and Non labels must not sit side by side
    within a few px of the same vertex — the cross-read failure this file
    exists to prevent. Each label must sit on its own branch: a diverging
    branch's label is centered over its own horizontal run, a straight
    drop's label is beside its own vertical."""
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "role": "question"},
            {"id": "Q2", "label": "Clause précise ?", "role": "question"},
            {"id": "Q3", "label": "Dispense de mise en demeure ?", "role": "question"},
            {"id": "O1", "label": "Droit de résoudre sans mise en demeure", "role": "outcome"},
            {"id": "Q4", "label": "Mise en demeure faite ?", "role": "question"},
            {"id": "O2", "label": "Droit après mise en demeure", "role": "outcome"},
            {"id": "O3", "label": "Pas de droit (mise en demeure requise)", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q1", "to": "Q2", "label": "Oui"},
            {"from": "Q2", "to": "Q3", "label": "Oui"},
            {"from": "Q2", "to": "Q4", "label": "Non"},
            {"from": "Q3", "to": "O1", "label": "Oui"},
            {"from": "Q4", "to": "O2", "label": "Oui"},
            {"from": "Q4", "to": "O3", "label": "Non"},
        ],
        "_auto_height": True,
    }
    _, svg = _dg_flowchart(spec)
    labels = [(float(x), float(y), t) for x, y, t in _texts(svg)
              if t in ("Oui", "Non")]
    # every edge labeled: 6 edges -> 6 labels (no silent drops)
    assert len(labels) == 6, f"6 edges must yield 6 labels, got {len(labels)}"
    for i, (x1, y1, t1) in enumerate(labels):
        for x2, y2, t2 in labels[i + 1:]:
            apart = abs(x1 - x2) >= 40 or abs(y1 - y2) >= 12
            assert apart, \
                f"fork labels {t1!r} ({x1:.0f},{y1:.0f}) and {t2!r} ({x2:.0f},{y2:.0f}) cluster at one vertex"


def test_straight_drop_label_sits_opposite_the_diverging_sibling():
    """A fork with one straight drop and one diverging branch must place the
    straight drop's label in the open half-plane: if the sibling diverges
    right, the straight label goes LEFT of the vertical (and vice versa)."""
    spec = {
        "nodes": [
            {"id": "Q", "label": "Question racine ?", "role": "question"},
            {"id": "S", "label": "Suite droite", "role": "question"},
            {"id": "R", "label": "Branche de droite", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q", "to": "S", "label": "Oui"},   # straight drop
            {"from": "Q", "to": "R", "label": "Non"},   # diverges right
        ],
        "_auto_height": True,
    }
    _, svg = _dg_flowchart(spec)
    oui = [(float(x), float(y)) for x, y, t in _texts(svg) if t == "Oui"]
    non = [(float(x), float(y)) for x, y, t in _texts(svg) if t == "Non"]
    assert len(oui) == 1 and len(non) == 1
    # the Non branch leaves to the right, so its label must be RIGHT of the
    # Oui label (which hugs the straight drop on the left side)
    assert non[0][0] > oui[0][0], \
        f"straight-drop label ({oui[0][0]:.0f}) must sit left of the right-diverging label ({non[0][0]:.0f})"


def test_shared_bus_labels_sit_at_their_own_drops():
    """Two edges whose horizontal runs overlap at the same gap level draw one
    shared line (a bus with two drops). On the résolution tree both 'Non'
    labels centered on their runs floated over the SAME drop and cross-read.
    Each conflicted edge must label its own final drop instead."""
    spec = {
        "nodes": [
            {"id": "Q4", "label": "Mise en demeure faite ?", "role": "question"},
            {"id": "Q6", "label": "Urgence ?", "role": "question"},
            {"id": "Q7", "label": "Mention de résolution faite ?", "role": "question"},
            {"id": "O3", "label": "Pas de droit (mise en demeure requise)", "role": "outcome"},
            {"id": "O5", "label": "Droit par notification", "role": "outcome"},
        ],
        "edges": [
            # Q4's Non run [Q4.x -> O3.x] overlaps Q6's Non run [Q7.x -> Q6.x]
            {"from": "Q4", "to": "O3", "label": "Non"},
            {"from": "Q6", "to": "O5", "label": "Oui"},
            {"from": "Q6", "to": "Q7", "label": "Non"},
        ],
        "_auto_height": True,
    }
    _, svg = _dg_flowchart(spec)
    labels = [(float(x), float(y), t) for x, y, t in _texts(svg)
              if t in ("Oui", "Non")]
    assert len(labels) == 3, f"3 edges must yield 3 labels, got {len(labels)}"
    nons = [(x, y) for x, y, t in labels if t == "Non"]
    assert len(nons) == 2
    # the two Non labels must sit apart in x (each above its own drop), not
    # stacked over the same column
    assert abs(nons[0][0] - nons[1][0]) >= 40, \
        f"bus labels must sit at their own drops, got x={nons}"


def test_edge_labels_never_overlap_a_node_box():
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Racine ?", "role": "question"},
            {"id": "A", "label": "Branche longue a", "role": "outcome"},
            {"id": "B", "label": "Branche longue b", "role": "outcome"},
        ],
        "edges": [
            {"from": "Q1", "to": "A", "label": "Oui"},
            {"from": "Q1", "to": "B", "label": "Non"},
        ],
        "_auto_height": True,
    }
    _, svg = _dg_flowchart(spec)
    labels = [(float(x), float(y), t) for x, y, t in
              re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*>'
                         r'(Oui|Non)</text>', svg)]
    assert len(labels) == 2, "both branch labels must render"
    boxes = [(float(x), float(y), float(w), float(h)) for x, y, w, h in
             re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" '
                        r'width="([\d.]+)" height="([\d.]+)"', svg)]
    for lx, ly, t in labels:
        # the label's own box (baseline-centered, ~14px tall)
        lr = (lx - 20, ly - 12, lx + 20, ly + 2)
        for bx, by, bw, bh in boxes:
            assert not (lr[0] < bx + bw and bx < lr[2]
                        and lr[1] < by + bh and by < lr[3]), \
                f"edge label {t!r} overlaps a node box"


# ──────────────────────────────────────────────────────────────────────
# Code #6: procedure trees were sliced to visual_items (12) — a 14-node
# tree lost its last outcomes AND every edge into them. The visuals cap
# must not apply to decision trees.
# ──────────────────────────────────────────────────────────────────────
def test_procedure_tree_14_nodes_all_render():
    nodes = [{"id": "Q0", "label": "racine ?", "role": "question"}]
    nodes += [{"id": f"Q{i}", "label": f"question {i} ?", "role": "question"}
              for i in range(1, 7)]
    nodes += [{"id": f"O{i}", "label": f"issue {i}", "role": "outcome"}
              for i in range(1, 8)]
    edges = [{"from": f"Q{i - 1}", "to": f"Q{i}", "label": "Oui"}
             for i in range(1, 7)]
    edges += [{"from": "Q6", "to": f"O{i}", "label": "Non"} for i in range(1, 8)]
    result = {
        "mode": "procedure", "title": "Arbre quatorze noeuds",
        "question": "Une question ?",
        "nodes": [{"id": n["id"], "label": n["label"],
                   "kind": "question" if n["role"] == "question" else "outcome",
                   "outcome": "right" if n["role"] == "outcome" else None}
                  for n in nodes],
        "edges": edges,
    }
    pages, _, _ = render_folio(result)
    for i in range(1, 8):
        assert f"issue {i}" in pages[0], f"outcome O{i} was dropped by the visuals cap"


# ──────────────────────────────────────────────────────────────────────
# Code #7: a skip-level edge (Q1 --Non--> grandchild) routed straight down
# THROUGH the intermediate node in the same column — the line cut the box
# in half and its label sat on the box border. Edge paths must avoid every
# intermediate node box.
# ──────────────────────────────────────────────────────────────────────
def test_edge_paths_never_cross_intermediate_nodes():
    spec = {
        "nodes": [
            {"id": "Q1", "label": "Clause expresse ?", "role": "question"},
            {"id": "Q2", "label": "Clause précise ?", "role": "question"},
            {"id": "Q5", "label": "Inexécution grave ?", "role": "question"},
            {"id": "O1", "label": "Droit de résoudre", "role": "outcome"},
    ],
        "edges": [
            {"from": "Q1", "to": "Q2", "label": "Oui"},
            {"from": "Q1", "to": "Q5", "label": "Non"},
            {"from": "Q2", "to": "O1", "label": "Oui"},
        ],
    }
    _, svg = _dg_flowchart(spec)
    boxes = [(float(x), float(y), float(w), float(h)) for x, y, w, h in
             re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" '
                        r'width="([\d.]+)" height="([\d.]+)" rx="10"', svg)]
    assert len(boxes) == 4, "all four nodes must render"
    q2 = boxes[1]  # the intermediate node, directly below Q1
    paths = re.findall(r'<path d="M ([^"]+)" fill="none"', svg)
    assert paths, "edge paths must render"
    for d in paths:
        pts = [tuple(float(v) for v in pair.split()) for pair in d.split(" L ")]
        for i in range(len(pts) - 1):
            (ax, ay), (bx, by) = pts[i], pts[i + 1]
            if ax == bx:  # vertical segment
                assert not (q2[0] < ax < q2[0] + q2[2]
                            and max(ay, by) > q2[1] and min(ay, by) < q2[1] + q2[3]), \
                    "edge path crosses the intermediate node box"


def test_timeline_compound_offset_sorts_before_round_date():
    """Iteration_04 vision QA (bail_02 p5): "J+9 ans − 6 mois" (congé donné
    6 mois AVANT l'échéance) was rendered AFTER "J+9 ans" because the J-regex
    only accepted single terms — a chronology inversion on a legal deadline
    is the one visual defect that can cost a right. Compound signed offsets
    now parse and sum."""
    from svg_renderer import _dg_timeline
    spec = {"type": "timeline", "milestones": [
        {"date": "J0", "label": "Signature"},
        {"date": "J+9 ans", "label": "Fin du bail"},
        {"date": "J+9 ans − 6 mois", "label": "Notice de congé"},
    ]}
    _h, svg = _dg_timeline(spec)
    order = [svg.index("Signature"), svg.index("Notice de con"),
             svg.index("Fin du bail")]
    assert order == sorted(order), \
        "notice de congé (J+9 ans − 6 mois) must render BEFORE fin du bail (J+9 ans)"
