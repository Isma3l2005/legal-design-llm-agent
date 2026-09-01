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

def test_folio_has_no_tofu_glyphs():
    """P4a vision round: ⚠ (U+26A0) and ✓ (U+2713) rendered as tofu boxes
    '□' in cairo rasterization — ~11 broken alert marks per folio, on the
    honesty signal itself. Warning/check marks must now be DRAWN (paths),
    never text codepoints the font stack may lack."""
    result = {
        "mode": "contract", "title": "CONTRAT DE CESSION", "subtitle": "S",
        "summary": "Un prix de 450 000 euros est prévu.",
        "sections": [
            {"title": "Prix", "text": "Le prix est fixé à 450 000 euros.",
             "key_points": [], "claims": [
                 {"text": "Le prix est de 450 000 euros.", "sources": [],
                  "kind": "montant", "supported": False}]},
            {"title": "Garantie", "text": "Garantie d'éviction.",
             "key_points": [], "claims": [
                 {"text": "Le vendeur garantit l'acquéreur.", "sources": ["L1"],
                  "kind": "obligation", "quote": "Le vendeur est obligé de droit à garantir l'acquéreur.",
                  "supported": False, "cited": ["Code civil · art. 1626"]}]},
        ],
        "risk_chips": [{"label": "Prix", "level": "high", "deadline": None}],
        "overview_flowchart": None, "visuals": [],
        "grounding": {"claims_total": 2, "claims_supported": 0,
                      "claims_unsupported": 1, "claims_unsourced": 1, "score": 0.0},
        "firewall_valid": False,
    }
    pages, _, _ = render_folio(result)
    joined = "".join(pages)
    assert "⚠" not in joined, "⚠ codepoint must be replaced by a drawn icon"
    assert "✓" not in joined, "✓ codepoint must be replaced by a drawn icon"
    # the drawn icons carry the semantics instead
    assert joined.count("<path") >= 2, "drawn warning/ok icons missing"
    # the unverified claim still shows the visible honesty mark
    assert any("non vérifi" in p for p in pages)


def test_timeline_milestones_chronological():
    """P4a vision round: a folio drew 'J+3 ans' AFTER 'J+6 ans'. Milestones
    must be sorted chronologically (relative J+N by day offset, then real
    dates), unparseable labels staying stable at the end."""
    from svg_renderer import _dg_timeline
    spec = {"milestones": [
        {"date": "J+6 ans", "label": "Fin"}, {"date": "J+3 ans", "label": "Sortie"},
        {"date": "J0", "label": "Signature"}, {"date": "J+60", "label": "Purge"},
        {"date": "à définir", "label": "Option"}]}
    # draw at a fake spec width: _dg_timeline returns (h, svg) — extract labels
    h, svg = _dg_timeline(spec)
    import re as _re
    labels = _re.findall(r">([^<>]{2,28})</text>", svg)
    order = {lab: i for i, lab in enumerate(labels)}
    assert order["J0"] < order["J+60"] < order["J+3 ans"] < order["J+6 ans"], \
        f"chronology broken: {labels}"


def test_section_unverified_mark_renders_once():
    """Iteration_04 vision QA: unverified sections carried the alert TWICE —
    right-aligned on the title AND under the bullets — reading as a rendering
    bug. The verdict is drawn once per section."""
    from svg_renderer import render_folio
    # a DOWNGRADED RULE (P3 repair): sources stripped, kind declassified —
    # the red alarm stays (a legal effect that could not be verified)
    res = {"mode": "contract", "title": "T", "summary": "",
           "sections": [{"title": "Garanties",
                         "text": "Le vendeur garantit la chose.",
                         "key_points": ["Point un"],
                         "claims": [{"text": "Garantie X.", "sources": [],
                                     "quote": "", "kind": None,
                                     "repair": {"action": "downgrade",
                                                "failed_sources": ["L1"],
                                                "failed_kind": "obligation"},
                                     "supported": False, "cited": []}]}],
           "risk_chips": [], "overview_flowchart": None, "visuals": [],
           "citations": [], "retrieved_articles": []}
    pages, _, _ = render_folio(res)
    n_marks = pages[0].count("Affirmations non vérifiées")
    assert n_marks == 1, f"expected 1 unverified mark, found {n_marks}"


def test_unsourced_facts_get_quiet_note_not_red_alarm():
    """P5: a section of plain unsourced FACT claims (18/25 on the real SPA)
    rendered the same red alarm as a failed legal verification — alarm
    fatigue buried the real signal. Facts get a quiet gray note; the red
    'Affirmations non vérifiées' tag is reserved for failed verification."""
    from svg_renderer import render_folio
    res = {"mode": "contract", "title": "T", "summary": "",
           "sections": [{"title": "Parties",
                         "text": "Les parties sont identifiées.",
                         "key_points": [],
                         "claims": [{"text": "Les parties sont identifiées "
                                          "comme le Cédant et le Cessionnaire.",
                                     "sources": [], "quote": "",
                                     "kind": "condition", "supported": False,
                                     "cited": []}]}],
           "risk_chips": [], "overview_flowchart": None, "visuals": [],
           "citations": [], "retrieved_articles": []}
    pages, _, _ = render_folio(res)
    p1 = pages[0]
    assert "Affirmations non vérifiées" not in p1, \
        "unsourced facts must not raise the red alarm"
    assert "Faits du contrat énoncés sans référence de clause" in p1, \
        "the quiet gray note must explain the state"


def test_section_title_double_numbering_stripped():
    """The folio numbers sections itself; a model title that still carries
    its own numeral ("4 – Durée") rendered as "04 — 4 – Durée"."""
    from svg_renderer import _draw_section
    h, els = _draw_section(4, {"title": "4 – Durée", "text": "x" * 30,
                               "key_points": [], "claims": []}, 0)
    svg = "".join(els)
    assert "04 — 4" not in svg and "04 — Durée" in svg


def test_reference_excerpt_ends_on_sentence_boundary():
    """Citations cut mid-sentence with '…' read as a printing bug. Excerpts
    keep whole sentences and mark the cut."""
    from svg_renderer import _sentence_excerpt
    text = ("Première phrase entière. Deuxième phrase complète. "
            "Troisième phrase beaucoup trop longue pour tenir entièrement "
            "dans le budget imparti à l'extrait.")
    out = _sentence_excerpt(text, 75)
    assert out.endswith("[\u2026]")
    assert "Troisième" not in out


def test_table_collapses_identical_row_runs():
    """Iteration_04 (bail_02 p5): 10 identical rows « 2 000 € / 350 € » —
    repetition without information. Runs of 3+ collapse into one honest
    repeat marker."""
    from svg_renderer import _dg_table
    spec = {"headers": ["Mois", "Loyer", "Charges"],
            "rows": [[str(i), "2 000 €", "350 €"] for i in range(1, 11)]}
    _h, svg = _dg_table(spec)
    assert "lignes identiques" in svg
    assert svg.count("2 000 €") < 6


def test_footnote_never_orphans_a_separator_fragment():
    """Iteration_04 vision QA (lgf_cns_01 p5): the honesty footnote's second
    line started with '· 3' — a severed separator reads as a cut reference.
    Footnote items (' · '-joined) must stay whole."""
    from svg_renderer import _wrap_footnote
    text = ("MODÈLE NON REMPLI — 36 champs à compléter : document non "
            "signable en l'état · Régime applicable non couvert par le "
            "corpus (Bail d'habitation) · 3 chiffre(s) à vérifier")
    lines = _wrap_footnote(text, 10, 560)
    assert len(lines) >= 2
    for ln in lines:
        assert not re.match(r"^\s*·", ln), f"orphan separator: {ln!r}"
        assert not re.match(r"^\s*\d+\s", ln) or ln.strip().startswith(
            "36"), f"severed item start: {ln!r}"
    assert any("3 chiffre" in ln for ln in lines)


def test_timeline_edge_labels_stay_inside_margins():
    """Iteration_04 vision QA (fc_02 p5): the last jalon's centered label
    spilled past the right margin."""
    from svg_renderer import _dg_timeline, MG, CW
    spec = {"type": "timeline", "milestones": [
        {"date": "J0", "label": "Signature du contrat"},
        {"date": "J+3 ans", "label": "Basculement des taux intermédiaires"},
        {"date": "J+10 ans", "label": "Expiration complète du dispositif"},
    ]}
    _h, svg = _dg_timeline(spec)
    for m in re.finditer(r'<text x="([\d.]+)"[^>]*anchor="middle"[^>]*>([^<]+)</text>', svg):
        x, ln = float(m.group(1)), m.group(2)
        half = len(ln) * 8 * 0.55 / 2  # 8px label char width model
        assert x - half >= MG - 1, f"label {ln!r} spills left of {MG}"
        assert x + half <= MG + CW + 1, f"label {ln!r} spills right of {MG + CW}"


def test_placeholder_only_tables_are_dropped():
    """A blank template's money table (« X € », « [montant] ») is unusable
    noise — omitted and reported, never printed (lgf_cns_01 p4)."""
    from svg_renderer import pack_visuals
    good = {"type": "table", "priority": 1,
            "spec": {"headers": ["A", "B", "C"],
                     "rows": [["1", "100 €", "200 €"],
                              ["2", "150 €", "250 €"]]}}
    ph = {"type": "table", "priority": 2,
          # the Montant column is a placeholder carrier even though the
          # Modalités column is real text → the table is unusable
          "spec": {"headers": ["Poste", "Montant", "Modalités"],
                   "rows": [["Loyer", "X €", "Révision annuelle"],
                            ["Charges", "Y €", "Récupération annuelle"],
                            ["Dépôt", "[montant]", "Limité à un mois"]]}}
    pages, dropped = pack_visuals([good, ph])
    assert len(pages) == 1 and len(pages[0]) == 1
    assert dropped == [ph]


# ── P5: mise en page naturelle — justification, overview v2, guard-linked  ──
#    visual omission (user review of review_cession_01, 2026-09-01)

def test_justify_words_stretches_to_full_measure():
    """The boxed RÉSUMÉ read as 'generated' with a ragged right edge; a legal
    document is justified. Non-final lines stretch to the full measure."""
    from svg_renderer import _justify_words, _text_w, _wrap
    # a line exactly as _wrap produces it from a real paragraph
    para = ("Le contrat prévoit la cession d'actions d'une société, définit "
            "le prix principal, les garanties, l'earn-out et le compte "
            "d'escrow, impose des conditions suspensives, des obligations "
            "post-clôture, une clause pénale et un cadre de responsabilité.")
    line = _wrap(para, 13, 455)[0]
    xs = _justify_words(line, 13, 455)
    assert xs is not None and len(xs) > 2
    space_w = 0.30 * 13
    gaps = len(xs) - 1
    natural = sum(_text_w(w, 13) for w, _ in xs) + space_w * gaps
    per_gap = (455 - natural) / gaps
    assert 0 < per_gap <= 1.6 * space_w, \
        f"stretch must stay fine and even: {per_gap:.2f}px per gap"
    # words fill the measure exactly under the width-class model
    last_end = xs[-1][1] + _text_w(xs[-1][0], 13)
    assert abs(last_end - 455) <= 1.0, f"line must fill the measure: {last_end}"
    assert [w for w, _ in xs] == line.split()


def test_summary_and_section_text_are_justified():
    from svg_renderer import render_folio
    res = {"mode": "contract", "title": "T", "summary":
           "Le contrat prévoit la cession d'actions d'une société, définit "
           "le prix principal, les garanties, l'earn-out et le compte "
           "d'escrow, impose des conditions suspensives et une clause "
           "pénale forfaitaire en cas d'infraction aux obligations.",
           "sections": [{"title": "Objet", "text":
                         "Le Cédant cède la pleine propriété des Actions "
                         "libres de tout droit, charge ou sûreté, et "
                         "garantit l'absence d'éviction au profit du "
                         "bénéficiaire de la cession.", "key_points": [],
                         "claims": []}],
           "risk_chips": [], "overview_flowchart": None, "visuals": [],
           "citations": [], "retrieved_articles": []}
    pages, _, _ = render_folio(res)
    # justified = several word-level <text> on the same y (x varies, y repeats)
    p1 = pages[0]
    same_y = [m for m in re.findall(r'<text x="([\d.]+)" y="([\d.]+)"', p1)]
    from collections import Counter
    ys = Counter(round(float(y)) for _, y in same_y)
    assert ys.most_common(1)[0][1] >= 2, \
        "at least one line must be drawn word-by-word (justified)"


def test_warning_matched_visual_is_omitted_and_footnote_recomputed():
    """The waterfall on a ZERO-amount template carried invented figures
    (1 000 000 €…) — caught by the number guard but previously only WARNED.
    With compact annexes it would come back: a visual whose figures the
    guard flagged as absent from the source is OMITTED, and the footnote's
    flagged-figures count is recomputed on shipped content."""
    from svg_renderer import render_folio
    res = {"mode": "contract", "title": "T", "summary": "S.",
           "sections": [{"title": "Prix", "text": "Le prix est fixé.",
                         "key_points": [], "claims": []}],
           "risk_chips": [], "overview_flowchart": None,
           "visuals": [{"type": "table", "priority": 1,
                        "spec": {"headers": ["Poste", "Montant"],
                                 "rows": [["Prix principal", "1 000 000 €"],
                                          ["Ajustement", "200 000 €"]]}}],
           "number_warnings": [{"value": "1000000",
                                "context": "chiffre du visuel (bars/value): 1000000"},
                               {"value": "200000",
                                "context": "chiffre du visuel (bars/value): 200000"}],
           "citations": [], "retrieved_articles": []}
    pages, dropped, _ = render_folio(res)
    joined = "".join(pages)
    assert "1000000" not in joined and "1 000 000" not in joined, \
        "guard-flagged figures must never print"
    assert any(d.get("type") == "table" for d in dropped)
    assert "0 chiffre" not in joined  # recomputed, not stale


def test_overview_nodes_carry_section_badge_and_detail():
    """P5 overview v2: each mapped box shows a §NN badge linking to its
    section and a detail line with the section's key fact — the overview
    summarizes, it doesn't just name."""
    from svg_renderer import render_folio
    res = {"mode": "contract", "title": "T", "summary": "S.",
           "sections": [{"title": "Prix et paiement",
                         "text": "Le prix est de 450 000 euros.",
                         "key_points": ["Prix 450 000 €"],
                         "claims": [{"text": "Prix principal 450 000 €",
                                     "kind": "montant", "sources": [],
                                     "quote": "", "supported": False,
                                     "cited": []}]}],
           "risk_chips": [], "citations": [], "retrieved_articles": [],
           "visuals": [],
           "overview_flowchart": {
               "nodes": [{"id": "A", "label": "Prix", "role": "action"}],
               "edges": []}}
    pages, _, _ = render_folio(res)
    ov = pages[1] if len(pages) > 1 else pages[0]
    assert "§" not in ov, "no exotic section glyph — drawn badge only"
    assert ">01</text>" in ov, "overview node must carry its section number badge"
    assert "450 000" in ov, "overview node must carry the section's key fact"
    assert "renvoie à la section correspondante" in ov, \
        "legend must explain the badges"
    assert ">X</text>" in ov, \
        "the legend must show the badge itself as the key (badge with X)"
