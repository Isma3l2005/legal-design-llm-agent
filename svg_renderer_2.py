# svg_renderer.py — Legal Design Agent, A4 deterministic renderer
"""
Two modes:
  - "concept"  -> 1 page
  - "contract" -> folio <= 5 pages (review <=2, overview 1, visuals <=2)

Governor:
  - LLM proposes ranked visuals + 1 mermaid overview (parsed to native spec)
  - Code probes, packs by HEIGHT, caps, and footnotes what was dropped
  - Overflow is structurally impossible
"""
import re
import base64
import urllib.request
import xml.sax.saxutils as _xu

# ── Palette & typography ────────────────────────────────────────────────
A4_W, A4_H = 794, 1123
MG = 56                    # wider margin for legal-document look
CW = A4_W - 2 * MG
USABLE_Y_TOP = 158
USABLE_Y_BOT = 1020
USABLE = USABLE_Y_BOT - USABLE_Y_TOP

# Minimalist modern legal: SF Pro / Helvetica Neue for body,
# NY/Georgia serif only for the title (the single "law" cue).
SANS = "-apple-system, 'Helvetica Neue', 'Inter', 'Segoe UI', Arial, sans-serif"
SERIF = "'New York', 'Charter', Georgia, serif"

# Monochromatic + ONE deep accent. Sharp. No pastels.
# All text colors meet WCAG AA (>=4.5:1) on their backgrounds; UI/graphic
# colors meet >=3:1. `mute` and `arrow` were darkened from #787D85/#9AA0AA
# which failed contrast on white.
P = {
    "bg":     "#FFFFFF",   # pure white
    "ink":    "#0F1015",   # near-black ink
    "body":   "#3A3D44",   # body copy (10.9:1 on white)
    "mute":   "#5A6472",   # captions (6.0:1 on white, AA)
    "rule":   "#E6E7EB",   # hairlines
    "card":   "#FAFAFB",   # section cards (very light, near-white)
    "edge":   "#E2E4E9",   # card borders
    "dark":   "#1A1C23",   # footer/dark accents
    "law":    "#1F3A5F",   # THE accent: deep law navy
    "ok":     "#1F3A5F",   # minimal — same navy
    "warn":   "#5D6C7E",   # steel gray (5.4:1 on white, AA)
    "bad":    "#9B1C1C",   # deep red only for high risk (the only "color")
    "party":  "#F4F5F7",   # soft gray block
    "out":    "#F8F9FA",   # even softer
    "fleur":  "#0F1015",
    "alt":    "#F5F6F8",   # barely-there alt row
    "arrow":  "#6B7280",   # arrows: quiet gray (4.8:1 on white, UI-AA)
}

CAPS = {
    "max_sections": 8, "max_visuals": 6,
    "review_pages": 2, "visual_pages": 2, "visuals_per_page": 3,
    "visual_items": 9, "mermaid_nodes": 14,    "max_total_pages": 5,
}

# ── Localised template chrome (FR / EN) ─────────────────────────────────
# The rendered headings, footers and footnotes follow the source document
# language so an English contract yields an all-English deliverable.
L10N = {
    "fr": {
        "subtitle": "Analyse simplifiée — vue pour le client",
        "footer": "Confidentiel — Analyse générée, ne constitue pas un avis juridique",
        "plate_review": "REVUE · page {n}",
        "summary": "RÉSUMÉ",
        "vigilance": "POINTS DE VIGILANCE",
        "overview_title": "VUE D'ENSEMBLE",
        "overview_subtitle": "Architecture du contrat — schéma global",
        "plate_overview": "OVERVIEW",
        "visuals_title": "ANNEXES VISUELLES",
        "visuals_subtitle": "Diagrammes et tableaux explicatifs",
        "plate_visuals": "VISUELS · page {n}",
        "diagram": "DIAGRAMME · {label}",
        "concept_plate": "CONCEPT",
        "en_clair": "EN CLAIR",
        "points_cles": "POINTS CLÉS",
        "fondements": "FONDEMENTS",
        "spec_vide": "(spec vide)",
        "dia_app": "Diagramme disponible dans l'application.",
        "sections_omises": "Sections omises : {items}",
        "visuels_omis": "Visuels omis : {items}",
        "consultables": " — consultables dans la version interactive.",
    },
    "en": {
        "subtitle": "Plain-language analysis — for the client",
        "footer": "Confidential — Generated analysis, not legal advice",
        "plate_review": "REVIEW · page {n}",
        "summary": "SUMMARY",
        "vigilance": "KEY POINTS",
        "overview_title": "OVERVIEW",
        "overview_subtitle": "Contract structure — global diagram",
        "plate_overview": "OVERVIEW",
        "visuals_title": "VISUAL APPENDICES",
        "visuals_subtitle": "Explanatory diagrams and tables",
        "plate_visuals": "VISUALS · page {n}",
        "diagram": "DIAGRAM · {label}",
        "concept_plate": "CONCEPT",
        "en_clair": "IN PLAIN WORDS",
        "points_cles": "KEY POINTS",
        "fondements": "LEGAL BASIS",
        "spec_vide": "(empty spec)",
        "dia_app": "Diagram available in the application.",
        "sections_omises": "Sections omitted: {items}",
        "visuels_omis": "Visuals omitted: {items}",
        "consultables": " — see the interactive version.",
    },
}

def _l10n(lang, key, **kw):
    t = L10N.get(lang, L10N["fr"]).get(key, key)
    return t.format(**kw) if kw else t

# Stopword sets for chrome-language detection (title of the deliverable).
_FR_CHROME_STOP = {
    "de", "la", "le", "et", "des", "du", "pour", "sur", "dans", "au", "aux",
    "un", "une", "avec", "les", "en", "par", "contrat", "parties", "société",
    "societe", "entreprise", "actionnaires", "droit", "clause", "accord",
    "convention", "bail", "cession", "gestion", "conseil",
}
_EN_CHROME_STOP = {
    "the", "of", "and", "to", "for", "on", "with", "in", "a", "an", "by",
    "from", "as", "at", "agreement", "parties", "company", "shareholders",
    "rights", "clause", "contract", "management", "committee", "shares",
}

# ── SVG primitives ──────────────────────────────────────────────────────
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _e(s):
    s = _CTRL.sub(" ", str(s))
    return _xu.escape(s, {'"': "&quot;", "'": "&apos;"})


def _truncate(s, max_chars):
    s = _CTRL.sub(" ", str(s or "")).strip()
    if len(s) <= max_chars:
        return s
    if max_chars <= 1:
        return s[:max_chars]
    return s[:max_chars - 1] + "…"


def _as_dict(obj):
    """Defensive: accept dict or Pydantic model, always return a plain dict."""
    if obj is None:
        return {}
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", by_alias=True)
    if isinstance(obj, dict):
        return obj
    return {}

def _spaced(s):
    """Spread letters of each word with single spaces (real chars, not SVG letter-spacing).
    "RÉSUMÉ" -> "R É S U M É"; "POINTS DE VIGILANCE" -> "P O I N T S  D E  V I G I L A N C E".
    Uses actual space characters so cairosvg keeps the PDF text layer searchable
    and copy-pasteable (SVG letter-spacing makes cairosvg emit isolated glyphs)."""
    return "  ".join(" ".join(word) for word in str(s).split(" "))

def _label_clean(s, max_chars=32):
    """Sanitize LLM-supplied labels so renderer output is robust to messy input.
    Strips newlines/tabs/pipes, splits glued digit-letter runs ("180jours" -> "180 jours"),
    collapses whitespace, and caps length. Guarantees no label can break the SVG or
    overflow a node even if the model drifts from the prompt constraints."""
    s = re.sub(r'[\n\r\t|]+', ' ', str(s or ""))
    s = re.sub(r'-{3,}', ' ', s)
    s = re.sub(r'\s*(&)\s*', r' \1 ', s)
    s = re.sub(r'(\d)([a-zà-ÿ])', r'\1 \2', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:max_chars]

def _t(x, y, s, fs, fill, fam=SANS, bold=False, ls=None, anchor=None, italic=False):
    # ls= is accepted for backward compat but intentionally NOT emitted: SVG
    # letter-spacing breaks cairosvg's PDF text layer (each glyph placed
    # individually => unsearchable PDF). Use _spaced() in the caller instead.
    attrs = f' x="{x}" y="{y}" font-family="{fam}" font-size="{fs}" fill="{fill}"'
    if bold: attrs += ' font-weight="bold"'
    if anchor: attrs += f' text-anchor="{anchor}"'
    if italic: attrs += ' font-style="italic"'
    return f"<text{attrs}>{_e(s)}</text>"

def _rect(x, y, w, h, rx=0, fill=None, stroke=None, sw=0, filt=None):
    fill = fill or P["card"]
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"'
    if stroke:
        s += f' stroke="{stroke}" stroke-width="{sw or 1.5}"'
    if filt:
        s += f' filter="url(#{filt})"'
    return s + "/>"

def _line(x1, y1, x2, y2, stroke=None, sw=1.5):
    stroke = stroke or P["rule"]
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{sw}"/>'

# ── Editorial primitives (port of diagram-design design system) ─────────
# These implement the non-negotiable rules: opaque paper mask behind every
# node (arrows never bleed through), rounded right-angle (orthogonal) elbows
# with r=8, and arrow labels with an opaque mask + 6-10px gap above the line.

def _node(x, y, w, h, fill=None, stroke=None, sw=1, rx=6, mask=True):
    """Editorial node: opaque paper mask (prevents arrow bleed) + styled box.
    Returns a list of SVG strings (mask first, then box)."""
    els = []
    if mask:
        els.append(_rect(x, y, w, h, rx=rx, fill=P["bg"]))
    els.append(_rect(x, y, w, h, rx=rx, fill=fill or P["card"], stroke=stroke or P["edge"], sw=sw))
    return els

def _elbow(sx, sy, tx, ty, r=8, stroke=None, sw=1, marker=True):
    """Rounded right-angle (orthogonal) connector with quarter-arc elbows.
    Mandatory per diagram-design: no diagonal lines between off-axis nodes.
    Returns the SVG path string."""
    stroke = stroke or P["arrow"]
    r = min(r, abs(tx - sx) // 2, abs(ty - sy) // 2)
    r = max(0, r)
    d = f"M {sx} {sy}"
    if tx == sx:
        # vertical straight
        d += f" L {tx} {ty}"
    elif ty == sy:
        # horizontal straight
        d += f" L {tx} {ty}"
    else:
        # orthogonal with rounded elbow
        d += f" L {sx} {ty - r if ty > sy else ty + r}"
        d += f" Q {sx} {ty} {sx + r if tx > sx else sx - r} {ty}"
        d += f" L {tx} {ty}"
    m = f' marker-end="url(#arr)"' if marker else ""
    return f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{sw}"{m}/>'

def _arrow_label(x, y, text, fs=8, fill=None, gap=8):
    """Arrow label with opaque mask + gap above the connector. All-caps,
    mono-style, centered. The mask prevents the line bleeding through."""
    fill = fill or P["mute"]
    text = _label_clean(text, 14).upper()
    if not text:
        return ""
    w = max(20, len(text) * (fs * 0.62) + 8)
    h = fs + 4
    mask_y = y - h - gap
    els = [_rect(x - w // 2, mask_y, w, h, rx=2, fill=P["bg"])]
    els.append(_t(x, mask_y + h - 3, text, fs, fill, anchor="middle", bold=True))
    return "".join(els)

def _fleuron(x, y):
    r = f'<rect x="-3.2" y="-16" width="6.4" height="32" rx="3.2" fill="{P["fleur"]}"/>'
    return (f'<g transform="translate({x},{y})">{r}'
            f'{r[:-2]} transform="rotate(45)"/>'
            f'{r[:-2]} transform="rotate(90)"/>'
            f'{r[:-2]} transform="rotate(135)"/></g>')

def _wrap(text, fs, max_w, fam=SANS):
    char_w = fs * 0.60 if "Georgia" in fam else fs * 0.55
    mc = max(8, int(max_w / char_w))

    words = []
    for w in str(text or "").split():
        w = _CTRL.sub(" ", w).strip()
        if not w:
            continue
        while len(w) > mc:
            words.append(w[:mc])
            w = w[mc:]
        words.append(w)

    out, cur = [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if len(t) <= mc:
            cur = t
        else:
            if cur:
                out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    return out or [""]

DEFS = (f'<defs><marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" '
        f'markerWidth="6" markerHeight="6" orient="auto">'
        f'<path d="M0,0 L10,5 L0,10 Z" fill="{P["arrow"]}"/></marker>'
        f'</defs>')

# ── Page chrome ─────────────────────────────────────────────────────────
# ── Sentinel deprecated — no longer used ─────────────────────────────────────
# _PAGE_SENTINEL kept for backward compat but not used in render_folio
_PAGE_SENTINEL = "\u0001PAGE_NUM\u0001"

def _page_chrome(title, subtitle="", plate_label="", page=None, total=None, footnote_text=None, lang="fr"):
    """Minimalist A4 chrome. No ornaments, one accent rule, sharp typography."""
    elems = [f'<rect width="{A4_W}" height="{A4_H}" fill="{P["bg"]}"/>']

    # Strong title: larger serif, all-caps, with a thin accent rule under it.
    title_w = CW - (170 if plate_label else 0)
    fs = 32
    while fs > 22 and len(_wrap(title, fs, title_w)) > 1:
        fs -= 2
    title_lines = _wrap(title, fs, title_w)
    title_line = title_lines[0] if title_lines else ""
    max_title_chars = max(10, int(title_w / (fs * 0.55)))
    title_line = _truncate(title_line, max_title_chars).upper()
    elems.append(_t(MG, 74, title_line, fs, P["ink"], SERIF, bold=True))

    # Accent rule under the title — the single signature strip.
    elems.append(_rect(MG, 92, 56, 3, rx=0, fill=P["law"]))

    if subtitle:
        elems.append(_t(MG, 118, _truncate(subtitle, 96), 13, P["body"], fam=SANS))

    # Plate label — uppercase, small, top-right, low-contrast
    if plate_label:
        elems.append(_t(A4_W - MG, 32, _spaced(plate_label.upper()), 9, P["mute"], SANS, bold=True, anchor="end"))

    # Hairline rule above footer area
    elems.append(_line(MG, 1020, MG + CW, 1020, stroke=P["rule"], sw=1))

    if footnote_text:
        lines = _wrap(footnote_text, 10, CW)[:2]
        for i, ln in enumerate(lines):
            elems.append(_t(MG, 996 + i * 13, _truncate(ln, 150), 10, P["mute"], italic=True))

    # Footer: minimal — left: document type marker; right: page count.
    footer_text = _l10n(lang, "footer")
    if page is not None and total is not None:
        elems.append(_t(MG, 1044, footer_text, 9, P["mute"]))
        elems.append(_t(A4_W - MG, 1044, f"{page} / {total}",
                        10, P["body"], SANS, bold=True, anchor="end"))
    elif page is not None:
        elems.append(_t(MG, 1044, footer_text, 9, P["mute"]))
        elems.append(_t(A4_W - MG, 1044, f"{page}",
                        10, P["body"], SANS, bold=True, anchor="end"))
    return elems

def _assemble(elems):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {A4_W} {A4_H}">'
            f'{DEFS}{"".join(elems)}</svg>')

# ── Block helpers ───────────────────────────────────────────────────────
def _draw_section(n, sec, y_start):
    """Section with a sharp numbered marker bar (law-navy accent), quiet rule, tight text."""
    sec = _as_dict(sec)
    full_pl = _wrap(sec.get("text", ""), 13, CW - 20)
    max_text_lines = 16
    pl = full_pl[:max_text_lines]
    if len(full_pl) > max_text_lines and pl:
        pl[-1] += "…"

    kps = [kp for kp in sec.get("key_points", []) if kp and str(kp).strip()]
    bl = []
    used_lines = 0
    max_kp_lines = 10
    for kp in kps:
        lines = _wrap(kp, 12, CW - 40)[:2]
        if used_lines + len(lines) > max_kp_lines:
            remaining = max_kp_lines - used_lines
            if remaining <= 0:
                break
            lines = lines[:remaining]
            if lines:
                lines[-1] += "…"
        bl.append(lines)
        used_lines += len(lines)

    title_h = 28
    h = title_h + 16 * 1 + 18 * len(pl) + 6 + sum(len(l) for l in bl) * 20 + 14
    section_title = f"{n:02d} — {str(sec.get('title', ''))}"
    section_title = _truncate(section_title, 64)

    # Each section gets a named anchor (#sec-NN) so the overview flowchart
    # nodes can deep-link to it in the interactive web view.
    els = [
        # Sharp number marker: vertical accent bar on the left
        _rect(MG, y_start - 1, 2, 14, fill=P["law"]),
        f'<a id="sec-{n:02d}" href="#sec-{n:02d}">'
        f'<text x="{MG + 10}" y="{y_start + 11}" font-family="{SANS}" font-size="14" '
        f'fill="{P["ink"]}" font-weight="bold">{_e(section_title)}</text></a>',
        # Hairline under the section title
        _line(MG, y_start + 20, MG + CW, y_start + 20, stroke=P["rule"], sw=0.75),
    ]
    yy = y_start + 36
    for ln in pl:
        els.append(_t(MG, yy, ln, 13, P["body"]))
        yy += 18
    yy += 4
    for kp_lines in bl:
        for j, ln in enumerate(kp_lines):
            if j == 0:
                # Sharp hyphens instead of dots
                els.append(_t(MG + 2, yy, "—", 11, P["law"], bold=True))
            els.append(_t(MG + 22, yy, ln, 12, P["body"]))
            yy += 20
    return h, els


def _draw_risk_chips(chips, y_start, lang="fr"):
    """Risk chips as full-width rows — each label is shown in full, never
    truncated. A small accent dot + the label on one line, wrapped to 2 lines
    only if the label is genuinely longer than the content width. This keeps
    legal vigilance points readable and never cuts a word."""
    if not chips:
        return 0, []
    els = [_t(MG, y_start, _l10n(lang, "vigilance"), 10, P["mute"], SANS, bold=True)]
    yy = y_start + 24
    row_h = 24
    for chip in chips[:8]:
        chip = _as_dict(chip)
        lab = _label_clean(chip.get("label", ""), 80)
        lvl = chip.get("level", "medium")
        # Restrained: same navy for low/medium, deep red only for high
        accent = P["law"] if lvl in ("low", "medium") else P["bad"]
        # Wrap the label to the content width (dot + 12px gap + text)
        lines = _wrap(lab, 12, CW - 30)[:2]
        # Draw a thin rule under each row for a clean, structured list
        els.append(_line(MG, yy + 20, MG + CW, yy + 20, stroke=P["rule"], sw=0.75))
        els.append(f'<circle cx="{MG + 6}" cy="{yy + 8}" r="3.4" fill="{accent}"/>')
        for j, ln in enumerate(lines):
            els.append(_t(MG + 20, yy + 12 + j * 16, ln, 12, P["ink"]))
        yy += row_h + (16 if len(lines) > 1 else 0)
    height = yy - y_start + 6
    return height, els

# ── Typed SVG diagrams ──────────────────────────────────────────────────
def _dg_flowchart(spec, node_links=None, max_nodes=None):
    """Layered graph layout (simplified Sugiyama) with orthogonal routing.
    Defensive: accepts edges with 'from'/'to' OR 'from_node'/'to_node' keys.
    Drops edges referencing missing nodes; dedupes node ids.

    node_links: optional {node_id: href}. When a node has an entry, it is
    wrapped in an SVG <a> so the overview diagram can deep-link to a section
    in the interactive web view. PDF export is unaffected (cairosvg renders
    the anchor target but the SVG stays valid).

    max_nodes: optional cap on the number of nodes rendered (detail pruning).
    When set, nodes are kept in priority order (source/outcome first, then by
    degree) and edges referencing pruned nodes are dropped, so the diagram
    stays clean and readable at lower detail levels.
    """
    spec = _as_dict(spec)
    node_links = node_links or {}
    raw_nodes = (spec.get("nodes") or [])
    nodes, seen = [], set()
    for i, n in enumerate(raw_nodes):
        n = _as_dict(n)
        nid = str(n.get("id") or f"N{i}")
        if nid in seen:
            continue
        seen.add(nid)
        nodes.append({"id": nid, "label": n.get("label", nid), "role": n.get("role", "action")})
    if not nodes:
        return 0, ""
    raw_edges = spec.get("edges") or []
    edges = []
    for e in raw_edges:
        e = _as_dict(e)
        a = str(e.get("from") or e.get("from_node") or "")
        b = str(e.get("to") or e.get("to_node") or "")
        if a in seen and b in seen:
            edges.append({"from": a, "to": b, "label": e.get("label", "")})

    # Density budget (4/10, diagram-design rule): cap at CAPS["visual_items"].
    # Keep structural anchors (party/outcome) and the most-connected nodes so
    # the reduced diagram stays meaningful — never just the first N.
    cap = max_nodes if max_nodes else CAPS["visual_items"]
    if cap and len(nodes) > cap:
        degree = {}
        for e in edges:
            degree[e["from"]] = degree.get(e["from"], 0) + 1
            degree[e["to"]] = degree.get(e["to"], 0) + 1
        def _keep_key(n):
            role = n.get("role", "action")
            return (0 if role in ("party", "outcome") else 1, -degree.get(n["id"], 0))
        nodes.sort(key=_keep_key)
        kept = nodes[:cap]
        kept_ids = {n["id"] for n in kept}
        edges = [e for e in edges if e["from"] in kept_ids and e["to"] in kept_ids]
        nodes = kept
        seen = kept_ids

    BW, BH, GX, GY = 180, 48, 40, 60    # auto_height: grow each node to fit its full label (up to 4 lines) so the
    # overview shows maximum info without mid-word truncation. Layer height is
    # driven by the tallest node in that layer.
    auto_height = bool(spec.get("_auto_height")) or bool(node_links)
    node_map = {n["id"]: n for n in nodes}
    ids = [n["id"] for n in nodes]
    children = {i: [] for i in ids}
    parents = {i: [] for i in ids}
    for e in edges:
        a, b = e["from"], e["to"]
        children[a].append(b)
        parents[b].append(a)

    # Edge fan-out/in counts — diverging edges label each target's drop, converging edges label each source's drop.
    src_count, tgt_count = {}, {}
    for e in edges:
        src_count[e["from"]] = src_count.get(e["from"], 0) + 1
        tgt_count[e["to"]] = tgt_count.get(e["to"], 0) + 1

    # Step 1: longest-path layering with cycle guard
    layers = {}
    def assign(v, stack):
        if v in layers or v in stack:
            return layers.get(v, 0)
        stack.add(v)
        deep = 0
        for p in parents[v]:
            assign(p, stack)
            deep = max(deep, layers.get(p, 0) + 1)
        stack.discard(v)
        layers[v] = deep
        return deep
    for n in ids:
        assign(n, set())
    for n in ids:
        layers.setdefault(n, 0)

    by_layer = {}
    for nid, lv in layers.items():
        by_layer.setdefault(lv, []).append(nid)

    # Step 2: barycenter crossing minimization (up + down sweeps)
    order = {lv: list(ns) for lv, ns in by_layer.items()}
    max_layer = max(order) if order else 0

    def bary(node_ids, neighbour_layer):
        nb = order.get(neighbour_layer, [])
        out = []
        for nid in node_ids:
            conns = parents[nid] if neighbour_layer < layers.get(nid, 0) else children[nid]
            pos = [nb.index(c) for c in conns if c in nb]
            out.append((nid, sum(pos) / len(pos) if pos else 0.0))
        out.sort(key=lambda t: t[1])
        return [t[0] for t in out]

    for _ in range(4):
        for lv in range(1, max_layer + 1):
            order[lv] = bary(order[lv], lv - 1)
        for lv in range(max_layer - 1, -1, -1):
            order[lv] = bary(order[lv], lv + 1)

    # Step 3: adaptive box width so the widest layer always fits in CW.
    # With auto_height, node heights grow to fit full labels (no mid-word cut)
    # and each layer's vertical extent is the max of its nodes.
    positions = {}
    node_h = {nid: BH for nid in ids}
    node_lines = {}
    if auto_height:
        for nid in ids:
            label = _label_clean(node_map[nid].get("label", ""), 64)
            # Wrap at default width first to estimate line count; final text
            # is re-wrapped to the adaptive box width below (Step 3b).
            lines = _wrap(label, 11, BW - 20)[:4]
            if not lines:
                lines = [""]
            node_lines[nid] = lines
            node_h[nid] = max(BH, 20 + len(lines) * 14 + 8)
    # Cumulative y-offset so heterogeneous layer heights never overlap.
    layer_y = {}
    cursor = 0
    for lv in sorted(order):
        layer_y[lv] = cursor
        ns = order[lv]
        lv_h = max((node_h[nid] for nid in ns), default=BH)
        cursor += lv_h + GY
    for lv in sorted(order):
        ns = order[lv]
        n = len(ns)
        bw = max(24, min(BW, (CW - (n - 1) * GX) // n))
        lw = n * bw + (n - 1) * GX
        start_x = MG + (CW - lw) // 2
        lv_h = max((node_h[nid] for nid in ns), default=BH)
        # Re-wrap labels to the actual adaptive box width so no text overflows
        # a narrowed node (node_lines may have been sized at BW=180).
        if auto_height:
            for nid in ns:
                label = _label_clean(node_map[nid].get("label", ""), 64)
                lines = _wrap(label, 11, bw - 20)[:4]
                if not lines:
                    lines = [""]
                node_lines[nid] = lines
                node_h[nid] = max(BH, 20 + len(lines) * 14 + 8)
        for i, nid in enumerate(ns):
            positions[nid] = (start_x + i * (bw + GX), layer_y[lv], bw, lv_h)


    # Step 4: render nodes
    els = []
    for nid in ids:
        if nid not in positions:
            continue
        x, y, w, n_h = positions[nid]
        role = node_map[nid].get("role", "action")
        href = node_links.get(nid)
        if href:
            # Clickable node: wrap the whole node in an SVG <a> targeting the
            # section anchor (#sec-NN) in the interactive web view.
            els.append(f'<a href="{href}">')
        if role == "question":
            els.extend(_node(x, y, w, n_h, fill=P["card"], stroke=P["law"], sw=1, rx=6))
        else:
            fill = P["party"] if role == "party" else P["out"] if role == "outcome" else P["card"]
            els.extend(_node(x, y, w, n_h, fill=fill, stroke=P["edge"], sw=1, rx=6))
        if auto_height and nid in node_lines:
            # Full, non-truncated label, centered vertically.
            lines = node_lines[nid]
            start_y = y + (n_h - len(lines) * 14) // 2 + 12
            for i, ln in enumerate(lines):
                els.append(_t(x + w // 2, start_y + i * 14, ln, 11, P["ink"], anchor="middle"))
        else:
            label = _label_clean(node_map[nid].get("label", ""), 48)
            lines = _wrap(label, 12, w - 20)[:2]
            max_chars = max(4, (w - 20) // 6)
            for i, ln in enumerate(lines):
                els.append(_t(x + w // 2, y + 20 + i * 16, _truncate(ln, max_chars), 12, P["ink"], anchor="middle"))
        if href:
            els.append("</a>")

    # Step 5: orthogonal edge routing (Manhattan: down → across → down)
    # Deduplicate identical edge labels that would overlap at the same y_mid
    # (e.g. "Escrow Earn-out" repeated on parallel edges) — render once.
    drawn_labels = set()
    for e in edges:
        a, b = e["from"], e["to"]
        if a not in positions or b not in positions:
            continue
        x1, y1, w1, h1 = positions[a]
        x2, y2, w2, h2 = positions[b]
        sx, sy = x1 + w1 // 2, y1 + h1
        tx, ty = x2 + w2 // 2, y2
        if y2 <= y1 + h1:
            y_mid = y1 + h1 + 22
        else:
            y_mid = sy + (ty - sy) // 2
        els.append(_elbow(sx, sy, tx, ty, r=8))
        if e.get("label"):
            lab = _label_clean(e["label"], 24)
            if len(lab) >= 2 and (y_mid, lab) not in drawn_labels:
                drawn_labels.add((y_mid, lab))
                if src_count.get(a, 0) > 1:
                    lx, anchor = tx, "middle"
                    if abs(lx - sx) < 10:
                        lx, anchor = sx + 6, "start"
                elif tgt_count.get(b, 0) > 1:
                    lx, anchor = sx + 6, "start"
                else:
                    lx, anchor = (sx + tx) // 2, "middle"
                els.append(_arrow_label(lx, y_mid, lab, fs=8, fill=P["mute"]))

    if auto_height:
        # Total height = cumulative layer positions (max node height + gap per
        # layer), computed in Step 3, so heterogeneous heights never overlap.
        h = cursor - GY + 12 if cursor else 0
    else:
        h = (max_layer + 1) * (BH + GY) + 12
    return h, "".join(els)

def _dg_timeline(spec):
    # Deduplicate milestones by (date, label) so the same event is not drawn
    # 2-3x in a row when the LLM emits it repeatedly.
    seen = set()
    ms = []
    for m in (spec.get("milestones") or [])[:14]:
        key = (m.get("date", ""), m.get("label", ""))
        if key in seen:
            continue
        seen.add(key)
        ms.append(m)
    ms = ms[:10]
    if not ms: return 0, ""
    x0, x1, n = MG + 60, MG + CW - 60, len(ms)
    step = (x1 - x0) / (n - 1) if n > 1 else 0
    lab_w = max(60, min(130, step - 12))
    # Stagger when crowded: forced on for 9+ milestones, conditional otherwise.
    stagger = 12 if (n > 8 or lab_w > step - 12) else 0
    els = [_line(x0, 40, x1, 40, stroke=P["arrow"], sw=1)]
    for i, m in enumerate(ms):
        x = x0 if n == 1 else x0 + i * step
        st = m.get("status", "future")
        # past = filled navy; current = filled steel; future = hollow (white
        # fill + navy stroke) so future events read as pending, never as red.
        if st == "past":
            col, stroke_col = P["ok"], P["ok"]
        elif st == "current":
            col, stroke_col = P["warn"], P["warn"]
        else:
            col, stroke_col = "#FFFFFF", P["law"]
        els.append(f'<circle cx="{x}" cy="40" r="6" fill="{col}" stroke="{stroke_col}" stroke-width="1"/>')
        els.append(_t(x, 62, m.get("date", ""), 10, P["body"], anchor="middle", bold=True))
        yoff = stagger if i % 2 else 0
        # Truncated multi-line labels end with an ellipsis so no word appears
        # silently cut (e.g. "Fin confidenti").
        lines = _wrap(m.get("label", ""), 8, lab_w)[:2]
        if len(_wrap(m.get("label", ""), 8, lab_w)) > 2 and lines:
            lines[-1] += " …"
        for j, ln in enumerate(lines):
            els.append(_t(x, 77 + yoff + j * 11, ln, 8, P["mute"], anchor="middle"))
    return 100 + stagger, "".join(els)

def _dg_risk(spec):
    risks = spec.get("risks", [])[:CAPS["visual_items"]]
    buckets = {"low": [], "medium": [], "high": []}
    for r in risks:
        buckets.setdefault(r.get("level", "medium"), []).append(r)
    cw = (CW - 40) / 3
    els, bottom = [], 44
    for i, (k, lab, col) in enumerate([("low", "Faible", P["ok"]),
                                       ("medium", "Mod\u00e9r\u00e9", P["warn"]),
                                       ("high", "\u00c9lev\u00e9", P["bad"])]):
        x = MG + i * (cw + 20)
        bucket = buckets.get(k, [])
        # Empty column: light rule fill with DARK text (near-white text on the
        # light fill was invisible at ~1.2:1). Populated columns keep the
        # accent fill with light text.
        if bucket:
            header_fill = col
            header_text_col = "#FFF8F2"
        else:
            header_fill = P["rule"]
            header_text_col = P["body"]
        els.append(_rect(x, 0, cw, 26, rx=6, fill=header_fill))
        els.append(_t(x + cw // 2, 17, lab, 12, header_text_col, anchor="middle", bold=True))
        yy = 40
        for r in bucket:
            els.append(f'<circle cx="{x + 5}" cy="{yy - 3}" r="3" fill="{col}"/>')
            for j, ln in enumerate(_wrap(r.get("concept", ""), 10, cw - 14)[:2]):
                els.append(_t(x + 12, yy + j * 13, ln, 10, P["body"]))
            yy += len(_wrap(r.get("concept", ""), 10, cw - 14)[:2]) * 13 + 2
            if r.get("description"):
                dl = _wrap(r["description"], 9, cw - 14)[:2]
                for j, ln in enumerate(dl):
                    els.append(_t(x + 12, yy + j * 12, ln, 9, P["mute"]))
                yy += len(dl) * 12
            if r.get("deadline"):
                els.append(_t(x + 12, yy + 10, r["deadline"], 9, P["mute"], italic=True))
                yy += 12
            yy += 10
        bottom = max(bottom, yy)
    return bottom + 8, "".join(els)

def _dg_table(spec):
    hd, rows = spec.get("headers", []), spec.get("rows", [])[:10]
    nc, cw = max(1, len(hd)), CW / max(1, len(hd))
    els = [_rect(MG, 0, CW, 26, fill=P["dark"])]
    for i, h in enumerate(hd):
        els.append(_t(MG + i * cw + 10, 18, _label_clean(h), 11, "#F0EEE2", bold=True))
    yy = 26
    for ri, row in enumerate(rows):
        # Wrap each cell to up to 2 lines with ellipsis; row height = tallest cell
        wrapped = []
        for c in row[:nc]:
            lines = _wrap(str(c), 11, cw - 20)
            if len(lines) > 2:
                lines = lines[:2]
                lines[-1] += " \u2026"
            wrapped.append(lines)
        row_h = 12 + (max(len(l) for l in wrapped) if wrapped else 1) * 14
        els.append(_rect(MG, yy, CW, row_h, fill=P["card"] if ri % 2 == 0 else P["alt"]))
        for i, lines in enumerate(wrapped):
            for j, ln in enumerate(lines):
                els.append(_t(MG + i * cw + 10, yy + 15 + j * 14, ln, 11, P["body"]))
        yy += row_h
    return yy + 8, "".join(els)

def _dg_org(spec):
    ents = spec.get("entities", [])[:CAPS["visual_items"]]
    if not ents: return 0, ""
    BW, BH = 220, 46
    els = []
    roots = [e for e in ents if not e.get("parent")]
    children = [e for e in ents if e.get("parent")]
    role_col = lambda r: {"buyer": P["law"], "seller": P["ok"], "target": P["warn"], "escrow": P["mute"]}.get(r, P["card"])

    # FLAT LAYOUT: peers (contract parties) when no parent-child hierarchy.
    # The LLM correctly omits "parent" for parallel parties (Cedant / Cessionnaire
    # / Cible / Escrow). Without this, all roots stacked at the same (x,y).
    # Adaptive box width: 4 entities at BW=220 would be 940px > CW=690, so shrink
    # boxes to fit (same rule as _dg_flowchart) — no entity clips off the page.
    if not children:
        n = len(roots)
        gap = 20
        bw = min(BW, (CW - (n - 1) * gap) // n)
        total_w = n * bw + (n - 1) * gap
        start_x = MG + (CW - total_w) // 2
        for i, r in enumerate(roots):
            x = start_x + i * (bw + gap)
            rc = role_col(r.get("role"))
            els.extend(_node(x, 20, bw, BH, fill=P["card"], stroke=rc, sw=1, rx=6))
            els.append(_t(x + bw // 2, 40, _wrap(r.get("name", ""), 11, bw - 16)[0], 12, P["ink"], anchor="middle", bold=True))
            els.append(_t(x + bw // 2, 56, (r.get("role", "") or "").upper(), 9, rc, anchor="middle", bold=True))
        return BH + 40, "".join(els)

    # HIERARCHICAL LAYOUT (actual org charts with parent -> children)
    # Distribute multiple roots horizontally so they never overlap at one x.
    n_roots = len(roots)
    if n_roots:
        gap = 20
        bw = min(BW, (CW - (n_roots - 1) * gap) // n_roots)
        total_w = n_roots * bw + (n_roots - 1) * gap
        start_x = MG + (CW - total_w) // 2
        for i, r in enumerate(roots):
            x = start_x + i * (bw + gap)
            rc = role_col(r.get("role"))
            els.extend(_node(x, 0, bw, BH, fill=P["party"], stroke=rc, sw=1, rx=6))
            els.append(_t(x + bw // 2, 28, r.get("name", ""), 13, P["ink"], anchor="middle", bold=True))
    n = len(children)
    if n:
        gap = max(24, min(220, (CW - n * BW) / (n + 1)))
        for i, c in enumerate(children):
            x = MG + gap + i * (BW + gap)
            rc = role_col(c.get("role"))
            els.extend(_node(x, 80, BW, BH, fill=P["card"], stroke=rc, sw=1, rx=6))
            els.append(_t(x + BW // 2, 100, c.get("name", ""), 12, P["ink"], anchor="middle", bold=True))
            els.append(_t(x + BW // 2, 116, c.get("role", ""), 10, rc, anchor="middle"))
            # Orthogonal elbow from root to child (no diagonal connector)
            els.append(_elbow(MG + CW // 2, BH, x + BW // 2, 80, r=8))
    h = 80 + BH + 10 if children else BH + 10
    return h, "".join(els)

def _dg_decision_tree(spec):
    # A decision tree IS a layered flowchart (question/outcome roles, Oui/Non
    # edge labels). Reuse _dg_flowchart: depth layering, crossing minimization,
    # adaptive width, orthogonal routing. No more crossing diagonals or overlaps.
    # The role == "question" styling in _dg_flowchart gives question nodes the
    # law-colored border, so the tree still reads as a tree.
    return _dg_flowchart(spec)

def _dg_checklist(spec):
    items = spec.get("items", [])[:CAPS["visual_items"]]
    if not items: return 0, ""
    els = []
    yy = 0
    for item in items:
        checked = item.get("checked", False)
        box_fill = P["ok"] if checked else "#fff"
        box_stroke = P["ok"] if checked else P["edge"]
        els.append(_rect(MG, yy, 18, 18, rx=4, fill=box_fill, stroke=box_stroke, sw=1))
        if checked:
            els.append(f'<path d="M {MG+4} {yy+9} L {MG+7} {yy+13} L {MG+14} {yy+5}" stroke="#fff" stroke-width="2" fill="none"/>')
        label = item.get("label", "")
        lines = _wrap(label, 12, CW - 40)
        for i, ln in enumerate(lines[:2]):
            els.append(_t(MG + 28, yy + 14 + i * 16, ln, 12, P["body"]))
        if item.get("deadline"):
            els.append(_t(MG + CW, yy + 14, item["deadline"], 11, P["mute"], anchor="end"))
        yy += max(28, 18 + len(lines[:2]) * 16) + 8
    return yy + 8, "".join(els)

def _dg_waterfall(spec):
    """Waterfall: ONLY render if all values are real numbers.
    If any value is a placeholder ([MONTANT], text), return 0 to signal drop."""
    bars = spec.get("bars", [])[:CAPS["visual_items"]]
    if not bars: return 0, ""
    # Require ALL values to be real numbers
    for b in bars:
        v = b.get("value")
        if not isinstance(v, (int, float)):
            return 0, ""  # signal: don't render, let governor drop it
    # NUMERIC MODE: all values are real
    els = []
    bw_bar = CW / max(1, len(bars))
    bar_w = min(100, bw_bar - 12)
    max_val = max(abs(b.get("value", 0)) for b in bars) or 1
    chart_h = 180
    base_y = chart_h + 20
    for i, bar in enumerate(bars):
        val = bar.get("value", 0)
        label = bar.get("label", "")
        kind = bar.get("type", "neutral")
        bx = MG + i * bw_bar + (bw_bar - bar_w) // 2
        col = {"base": P["law"], "positive": P["ok"], "negative": P["bad"], "total": P["dark"], "neutral": P["mute"]}.get(kind, P["mute"])
        h = int(abs(val) / max_val * chart_h)
        if kind == "negative":
            by = base_y
            els.append(_rect(bx, by, bar_w, h, rx=4, fill=col))
            els.append(_t(bx + bar_w // 2, by + h + 16, f"-{abs(val)}", 11, P["bad"], anchor="middle", bold=True))
        else:
            by = base_y - h
            els.append(_rect(bx, by, bar_w, h, rx=4, fill=col))
            val_label = f"+{val}" if kind == "positive" else str(val)
            els.append(_t(bx + bar_w // 2, by - 6, val_label, 11, col, anchor="middle", bold=True))
        for j, ln in enumerate(_wrap(label, 10, bar_w)[:2]):
            els.append(_t(bx + bar_w // 2, base_y + 32 + j * 12, ln, 10, P["body"], anchor="middle"))
    els.append(_line(MG, base_y, MG + CW, base_y, stroke=P["rule"], sw=1))
    return chart_h + 70, "".join(els)

# ── Editorial diagram types (port of diagram-design design system) ─────
# Design rules: 4px grid, no shadows, 1px hairlines, one accent, mono for
# technical sublabels. Each returns (height, svg_string) like the other _dg_*.

def _dg_tree(spec):
    """Tree: parent → children hierarchy. spec: {nodes:[{id,label,parent}], roots implicit}."""
    nodes = (spec.get("nodes") or [])[:CAPS["visual_items"]]
    if not nodes: return 0, ""
    BW, BH, GX, GY = 180, 40, 24, 48
    by_parent = {}
    for n in nodes:
        by_parent.setdefault(n.get("parent"), []).append(n)
    roots = by_parent.pop(None, []) or by_parent.pop("", [])
    if not roots:
        roots = [n for n in nodes if n.get("parent") is None]
    if not roots:
        roots = [nodes[0]]
    els = []
    def place(n, x, y, depth):
        els.append(_rect(x, y, BW, BH, rx=6, fill=P["card"], stroke=P["edge"]))
        els.append(_t(x + BW // 2, y + 24, _label_clean(n.get("label", ""), 40), 11, P["ink"], anchor="middle"))
        kids = by_parent.get(n.get("id"), [])[:4]
        if kids:
            kx = x - (len(kids) - 1) * (BW + GX) // 2
            for k in kids:
                els.append(_line(x + BW // 2, y + BH, kx + BW // 2, y + BH + GY, stroke=P["arrow"], sw=1))
                place(k, kx, y + BH + GY, depth + 1)
                kx += BW + GX
    place(roots[0], MG + (CW - BW) // 2, 0, 0)
    return 4 * (BH + GY) + 20, "".join(els)

def _dg_layers(spec):
    """Layer stack: stacked abstractions. spec: {layers:[{label,sub,accent}]}."""
    layers = (spec.get("layers") or [])[:8]
    if not layers: return 0, ""
    els = []
    y = 0
    for i, l in enumerate(layers):
        h = 44
        accent = l.get("accent") or (i == 0)
        fill = P["law"] if accent else P["card"]
        text_col = "#FFFFFF" if accent else P["ink"]
        els.append(_rect(MG, y, CW, h, rx=6, fill=fill, stroke=P["edge"]))
        els.append(_t(MG + 20, y + 24, _label_clean(l.get("label", ""), 60), 12, text_col, bold=accent))
        if l.get("sub"):
            els.append(_t(MG + CW - 20, y + 24, _label_clean(l["sub"], 30), 10, P["mute"] if not accent else "#D9D5CC", anchor="end"))
        y += h + 8
    return y, "".join(els)

def _dg_pyramid(spec):
    """Pyramid/funnel: ranked hierarchy. spec: {levels:[{label,value,accent}]}."""
    levels = (spec.get("levels") or [])[:6]
    if not levels: return 0, ""
    els = []
    y = 0
    n = len(levels)
    for i, lv in enumerate(levels):
        w = CW * (1 - 0.12 * i)
        x = MG + (CW - w) // 2
        h = 40
        accent = lv.get("accent") or (i == 0)
        fill = P["law"] if accent else P["card"]
        text_col = "#FFFFFF" if accent else P["ink"]
        els.append(_rect(x, y, w, h, rx=4, fill=fill, stroke=P["edge"]))
        els.append(_t(x + w // 2, y + 24, _label_clean(lv.get("label", ""), 50), 11, text_col, anchor="middle", bold=accent))
        y += h + 6
    return y, "".join(els)

def _dg_quadrant(spec):
    """Quadrant/2x2: two-axis positioning. spec: {quadrants:[{label,desc,accent}], items:[{label,x,y}]}."""
    qs = (spec.get("quadrants") or [])[:4]
    items = (spec.get("items") or [])[:8]
    if not qs: return 0, ""
    els = []
    qw = (CW - 20) // 2
    qh = 90
    labels = ["", "", "", ""]
    for i, q in enumerate(qs[:4]):
        x = MG + (i % 2) * (qw + 20)
        y = (i // 2) * (qh + 20)
        accent = q.get("accent")
        fill = P["law"] if accent else P["card"]
        text_col = "#FFFFFF" if accent else P["ink"]
        els.append(_rect(x, y, qw, qh, rx=8, fill=fill, stroke=P["edge"]))
        els.append(_t(x + 16, y + 24, _label_clean(q.get("label", ""), 30), 12, text_col, bold=accent))
        if q.get("desc"):
            els.append(_t(x + 16, y + 48, _label_clean(q["desc"], 40), 10, P["mute"] if not accent else "#D9D5CC"))
    for it in items:
        px = MG + (it.get("x", 0.5)) * CW
        py = (it.get("y", 0.5)) * (2 * qh + 20)
        els.append(f'<circle cx="{px}" cy="{py}" r="4" fill="{P["law"]}"/>')
        els.append(_t(px + 8, py + 4, _label_clean(it.get("label", ""), 24), 10, P["ink"]))
    return 2 * qh + 20, "".join(els)

def _dg_state(spec):
    """State machine: states + transitions. spec: {states:[{id,label,initial,final}], transitions:[{from,to,label}]}."""
    states = (spec.get("states") or [])[:8]
    trans = (spec.get("transitions") or [])[:12]
    if not states: return 0, ""
    els = []
    BW, BH, GX = 160, 44, 40
    n = len(states)
    total_w = n * BW + (n - 1) * GX
    x0 = MG + (CW - total_w) // 2
    y = 0
    for i, s in enumerate(states):
        x = x0 + i * (BW + GX)
        initial = s.get("initial")
        final = s.get("final")
        fill = P["law"] if initial else P["card"]
        text_col = "#FFFFFF" if initial else P["ink"]
        els.append(_rect(x, y, BW, BH, rx=20 if (initial or final) else 6, fill=fill, stroke=P["edge"]))
        els.append(_t(x + BW // 2, y + 24, _label_clean(s.get("label", ""), 30), 11, text_col, anchor="middle", bold=initial))
    for t in trans:
        a = next((i for i, s in enumerate(states) if s.get("id") == t.get("from")), None)
        b = next((i for i, s in enumerate(states) if s.get("id") == t.get("to")), None)
        if a is None or b is None: continue
        x1 = x0 + a * (BW + GX) + BW
        x2 = x0 + b * (BW + GX)
        ym = y + BH + 20
        els.append(_line(x1, y + BH, x1, ym, stroke=P["arrow"], sw=1))
        els.append(_line(x1, ym, x2, ym, stroke=P["arrow"], sw=1))
        els.append(_line(x2, ym, x2, y + BH, stroke=P["arrow"], sw=1))
        if t.get("label"):
            els.append(_t((x1 + x2) // 2, ym - 6, _label_clean(t["label"], 20), 9, P["mute"], anchor="middle"))
    return y + BH + 40, "".join(els)

def _dg_process(spec):
    """Process: multi-actor sequential workflow. spec: {steps:[{label,actor,accent}]}."""
    steps = (spec.get("steps") or [])[:8]
    if not steps: return 0, ""
    els = []
    BW, BH, GX = 150, 44, 30
    n = len(steps)
    total_w = n * BW + (n - 1) * GX
    x0 = MG + (CW - total_w) // 2
    y = 0
    for i, s in enumerate(steps):
        x = x0 + i * (BW + GX)
        accent = s.get("accent")
        fill = P["law"] if accent else P["card"]
        text_col = "#FFFFFF" if accent else P["ink"]
        els.append(_rect(x, y, BW, BH, rx=6, fill=fill, stroke=P["edge"]))
        els.append(_t(x + BW // 2, y + 20, _label_clean(s.get("label", ""), 30), 11, text_col, anchor="middle", bold=accent))
        if s.get("actor"):
            els.append(_t(x + BW // 2, y + 36, _label_clean(s["actor"], 20), 9, P["mute"] if not accent else "#D9D5CC", anchor="middle"))
        if i < n - 1:
            els.append(_line(x + BW, y + BH // 2, x + BW + GX, y + BH // 2, stroke=P["arrow"], sw=1))
    return y + BH + 20, "".join(els)

def _dg_swimlane(spec):
    """Swimlane: cross-functional flow. spec: {lanes:[{name,steps:[{label,accent}]}]}."""
    lanes = (spec.get("lanes") or [])[:4]
    if not lanes: return 0, ""
    els = []
    lane_h = 60
    y = 0
    for li, lane in enumerate(lanes):
        els.append(_rect(MG, y, 120, lane_h, rx=6, fill=P["alt"], stroke=P["edge"]))
        els.append(_t(MG + 60, y + lane_h // 2, _label_clean(lane.get("name", ""), 20), 11, P["ink"], anchor="middle", bold=True))
        steps = (lane.get("steps") or [])[:4]
        sx = MG + 140
        for si, s in enumerate(steps):
            w = 120
            accent = s.get("accent")
            fill = P["law"] if accent else P["card"]
            text_col = "#FFFFFF" if accent else P["ink"]
            els.append(_rect(sx, y + 8, w, lane_h - 16, rx=6, fill=fill, stroke=P["edge"]))
            els.append(_t(sx + w // 2, y + lane_h // 2, _label_clean(s.get("label", ""), 20), 10, text_col, anchor="middle", bold=accent))
            if si < len(steps) - 1:
                els.append(_line(sx + w, y + lane_h // 2, sx + w + 16, y + lane_h // 2, stroke=P["arrow"], sw=1))
            sx += w + 16
        y += lane_h + 8
    return y, "".join(els)

def _dg_gantt(spec):
    """Gantt: tasks and phases on a timeline. spec: {tasks:[{label,start,duration,accent}]}."""
    tasks = (spec.get("tasks") or [])[:8]
    if not tasks: return 0, ""
    els = []
    row_h = 36
    label_w = 200
    chart_w = CW - label_w - 20
    y = 0
    for i, t in enumerate(tasks):
        els.append(_t(MG, y + 24, _label_clean(t.get("label", ""), 30), 11, P["ink"]))
        start = t.get("start", 0)
        dur = t.get("duration", 1)
        x = MG + label_w + (start / 12) * chart_w
        w = max(8, (dur / 12) * chart_w)
        accent = t.get("accent")
        fill = P["law"] if accent else P["warn"]
        els.append(_rect(x, y + 8, w, row_h - 16, rx=4, fill=fill))
        y += row_h
    return y, "".join(els)

def _dg_nested(spec):
    """Nested: hierarchy by containment. spec: {groups:[{label,items:[{label,accent}]}]}."""
    groups = (spec.get("groups") or [])[:4]
    if not groups: return 0, ""
    els = []
    y = 0
    for g in groups:
        items = (g.get("items") or [])[:4]
        gh = 20 + len(items) * 40 + 20
        els.append(_rect(MG, y, CW, gh, rx=8, fill=P["alt"], stroke=P["edge"]))
        els.append(_t(MG + 16, y + 20, _label_clean(g.get("label", ""), 40), 12, P["ink"], bold=True))
        iy = y + 36
        for it in items:
            accent = it.get("accent")
            fill = P["law"] if accent else P["card"]
            text_col = "#FFFFFF" if accent else P["ink"]
            els.append(_rect(MG + 20, iy, CW - 40, 32, rx=6, fill=fill, stroke=P["edge"]))
            els.append(_t(MG + 36, iy + 20, _label_clean(it.get("label", ""), 50), 11, text_col, bold=accent))
            iy += 40
        y += gh + 12
    return y, "".join(els)


DIAGRAM_REGISTRY = {
    "flowchart": _dg_flowchart, "timeline": _dg_timeline,
    "risk_matrix": _dg_risk, "table": _dg_table, "org_chart": _dg_org,
    "decision_tree": _dg_decision_tree, "checklist": _dg_checklist,
    "waterfall": _dg_waterfall,
    "tree": _dg_tree, "layers": _dg_layers, "pyramid": _dg_pyramid,
    "quadrant": _dg_quadrant, "state": _dg_state, "process": _dg_process,
    "swimlane": _dg_swimlane, "gantt": _dg_gantt, "nested": _dg_nested,
}

def _probe(visual):
    t = visual.get("type")
    fn = DIAGRAM_REGISTRY.get(t)
    if not fn: return None, None
    spec = visual.get("spec", {}) or {}
    items = (spec.get("nodes") or spec.get("milestones") or spec.get("risks")
             or spec.get("rows") or spec.get("entities") or spec.get("items")
             or spec.get("bars") or spec.get("layers") or spec.get("levels")
             or spec.get("quadrants") or spec.get("states") or spec.get("steps")
             or spec.get("lanes") or spec.get("tasks") or spec.get("groups"))
    if not items or not isinstance(items, list) or len(items) > CAPS["visual_items"]:
        return None, None
    try:
        h, rendered = fn(spec)
    except Exception:
        return None, None
    if not (40 < h < USABLE - 60): return None, None
    return h, rendered

# ── Mermaid overview: parse into native spec for PDF-safe rendering ───
def _mermaid_to_spec(code):
    """Parse a mermaid flowchart into native flowchart spec (no foreignObject)."""
    nodes, edges, order = {}, [], []
    seen_order = set()
    line_pat = re.compile(
        r'^\s*(\w+)(?:\s*(?:\[([^\]]*)\]|\{([^}]*)\}|\(([^)]*)\)))?\s*'
        r'-->\s*(?:\|([^|]*)\|)?\s*'
        r'(\w+)(?:\s*(?:\[([^\]]*)\]|\{([^}]*)\}|\(([^)]*)\)))?'
    )
    for line in code.splitlines()[1:]:
        m = line_pat.match(line.strip())
        if not m: continue
        a_id, a_br, a_br2, a_par, edge_lbl, b_id, b_br, b_br2, b_par = m.groups()
        a_lab = a_br or a_br2 or a_par
        b_lab = b_br or b_br2 or b_par
        for nid, nlab in ((a_id, a_lab), (b_id, b_lab)):
            if nid not in nodes:
                nodes[nid] = nlab or nid
            if nid not in seen_order:
                order.append(nid)
                seen_order.add(nid)
        edges.append({"from": a_id, "to": b_id, "label": (edge_lbl or "").strip()})
    return {
        "nodes": [{"id": i, "label": nodes[i], "role": "action"} for i in order],
        "edges": edges,
    }

def _validate_mermaid(code):
    if not code or not isinstance(code, str): return None
    code = "\n".join(l for l in code.splitlines() if l.strip())
    if not re.match(r"^(flowchart|graph|timeline)\b", code): return None
    if code.count("-->") > CAPS["mermaid_nodes"]: return None
    if len(code) > 1800: return None
    return code

# ── Governor: pack by HEIGHT ───────────────────────────────────────────
def _visual_block_height(v, h):
    """Real block height consumed by a visual on the VISUELS page.
    = diagram label (24) + optional 'why' line (20) + diagram (h) + bottom gap (40).
    """
    v = _as_dict(v)
    return h + 24 + 40 + (20 if v.get("why") else 0)


def pack_visuals(visuals, max_pages=None):
    """Pack visuals into pages by real rendered height. Overflow is impossible —
    visuals exceeding capacity are routed to `dropped`."""
    if max_pages is None:
        max_pages = CAPS["visual_pages"]
    visuals = visuals or []
    if max_pages <= 0:
        return [], list(visuals)

    pages, cur, cur_h, dropped = [], [], 0, []
    vs = sorted(
        [_as_dict(v) for v in visuals if _as_dict(v)],
        key=lambda v: v.get("priority", 9),
    )[:CAPS["max_visuals"]]

    for v in vs:
        h, rendered = _probe(v)
        if h is None:
            dropped.append(v)
            continue
        inc = _visual_block_height(v, h)
        # Guard: a single visual taller than the usable zone is dropped,
        # not allowed to bust the page.
        if inc > USABLE:
            dropped.append(v)
            continue
        if cur and cur_h + inc > USABLE:
            pages.append(cur)
            cur, cur_h = [], 0
        if len(pages) >= max_pages:
            dropped.append(v)
            continue
        cur.append((v, h, rendered))
        cur_h += inc

    if cur and len(pages) < max_pages:
        pages.append(cur)
    elif cur:
        for v, _, _ in cur:
            dropped.append(v)

    return pages, dropped

# ── Plate builders (single-pass, no double-rebuild) ────────────────────
def _build_review_pages(result, total_pages, footnote_text=None, lang="fr"):
    """Build the REVUE section pages in one pass.
    Returns (pages: List[str], dropped_section_titles: List[str])."""
    title = result.get("title", "Document juridique")
    # Subtitle is template chrome: always localised to the detected language,
    # never taken from the LLM (which may emit it in the wrong language).
    subtitle = _l10n(lang, "subtitle")
    sections = result.get("sections", [])[:CAPS["max_sections"]]
    chips = result.get("risk_chips", [])
    dropped_section_titles: List[str] = []

    pages = []
    page_n = 1
    is_last = (page_n == total_pages)
    ft = footnote_text if is_last else None
    els = _page_chrome(title, subtitle, plate_label=_l10n(lang, "plate_review", n=page_n),
                       page=page_n, total=total_pages, footnote_text=ft, lang=lang)
    y = USABLE_Y_TOP

    # Summary block
    summary = result.get("summary", "")
    if summary:
        full_lines = _wrap(summary, 13, CW - 40)
        max_lines = max(2, int((USABLE - 140) / 18))
        lines = full_lines[:max_lines]
        if len(full_lines) > max_lines and lines:
            lines[-1] += "…"
        h = 46 + 18 * len(lines)
        els.append(_rect(MG, y, CW, h, rx=12, fill=P["card"], stroke=P["edge"]))
        els.append(_t(MG + 20, y + 24, _l10n(lang, "summary"), 12, P["law"], bold=True))
        for i, ln in enumerate(lines):
            els.append(_t(MG + 20, y + 44 + 18 * i, ln, 13, P["body"]))
        y += h + 26

    # Risk chips on page 1 (if space)
    if page_n == 1 and chips:
        ch, chip_els = _draw_risk_chips(chips, y, lang=lang)
        if y + ch < USABLE_Y_BOT - 60:
            els.extend(chip_els)
            y += ch + 34

    # Sections, packed to fit
    for n, sec in enumerate(sections, 1):
        h, sec_els = _draw_section(n, sec, y)
        if y + h > USABLE_Y_BOT - 30:
            # Flush current page
            is_last = (page_n == total_pages)
            ft = footnote_text if is_last else None
            # Rebuild footer/chrome of THIS page with current els — easiest:
            # store els, replace chrome on flush
            pages.append(_assemble(els))
            if page_n >= CAPS["review_pages"]:
                for dn, dsec in enumerate(sections[n - 1:], start=n):
                    dropped_section_titles.append(dsec.get("title", f"Section {dn}"))
                page_n += 1
                els = []
                break
            page_n += 1
            is_last = (page_n == total_pages)
            ft = footnote_text if is_last else None
            els = _page_chrome(title, subtitle, plate_label=_l10n(lang, "plate_review", n=page_n),
                               page=page_n, total=total_pages, footnote_text=ft, lang=lang)
            y = USABLE_Y_TOP
            h, sec_els = _draw_section(n, sec, y)
        els.extend(sec_els)
        y += h

    # Flush last page if it has ANY content beyond bare chrome
    if els:
        # A chrome-only page has ~6 elements (bg, title, subtitle, plate, 2 lines, footer)
        chrome_floor = 8
        if len(els) > chrome_floor or not pages:
            pages.append(_assemble(els))
    if not pages:
        # Defensive: never return empty — emit a single chrome page
        els = _page_chrome(title, subtitle, plate_label=_l10n(lang, "plate_review", n=1),
                           page=1, total=total_pages,
                           footnote_text=footnote_text if 1 == total_pages else None,
                           lang=lang)
        pages.append(_assemble(els))

    return pages, dropped_section_titles


def _build_overview_page(overview_spec, page, total, footnote_text=None, node_links=None, lang="fr", max_nodes=None):
    """Render overview using native flowchart spec — with vertical scale-to-fit."""
    els = _page_chrome(_l10n(lang, "overview_title"),
                       _l10n(lang, "overview_subtitle"),
                       plate_label=_l10n(lang, "plate_overview"), page=page, total=total,
                       footnote_text=footnote_text, lang=lang)
    if overview_spec and overview_spec.get("nodes"):
        ov_spec = _as_dict(overview_spec)
        ov_spec["_auto_height"] = True  # full labels, no mid-word truncation
        h, rendered = _dg_flowchart(ov_spec, node_links=node_links, max_nodes=max_nodes)
        if h:
            avail_h = USABLE - 40
            y_offset = USABLE_Y_TOP + 10
            if h > avail_h:
                # Scale down uniformly so the diagram always fits the page.
                # Scale around the left-margin origin (x=MG): the diagram is
                # laid out from x=MG, so a bare scale() would shift it right by
                # MG*(1-scale). Compose translate(MG) scale translate(-MG) so
                # the left margin is preserved.
                scale = avail_h / h
                els.append(
                    f'<g transform="translate({MG},{y_offset}) scale({scale:.3f}) translate({-MG},0)">{rendered}</g>'
                )
            else:
                els.append(f'<g transform="translate(0,{y_offset})">{rendered}</g>')
        else:
            els.append(_t(MG, 400, _l10n(lang, "spec_vide"), 13, P["mute"], italic=True))
    else:
        els.append(_t(MG, 400, _l10n(lang, "dia_app"),
                      13, P["mute"], italic=True))
    return _assemble(els)


def _build_visuals_page(packed, page, total, footnote_text=None, lang="fr"):
    els = _page_chrome(_l10n(lang, "visuals_title"), _l10n(lang, "visuals_subtitle"),
                       plate_label=_l10n(lang, "plate_visuals", n=page), page=page, total=total,
                       footnote_text=footnote_text, lang=lang)
    y = USABLE_Y_TOP
    for v, h, rendered in packed:
        label = v.get("type", "diagramme").replace("_", " ").upper()
        els.append(_t(MG, y, _l10n(lang, "diagram", label=label), 12, P["law"], bold=True))
        y += 24
        if v.get("why"):
            els.append(_t(MG + 4, y, _wrap(v["why"], 11, CW - 8)[0], 11, P["mute"], italic=True))
            y += 20
        els.append(f'<g transform="translate(0,{y})">{rendered}</g>')
        y += h + 40
    return _assemble(els)


def _node_to_section_links(nodes, sections):
    """Map overview flowchart nodes to section anchors (#sec-NN) via fuzzy
    label matching. A node links to the section whose title shares the most
    meaningful tokens with the node label, provided at least one meaningful
    token matches (>= 3 chars). Nodes with no match are left non-clickable.
    """
    import re as _re_n2s
    links = {}
    if not nodes or not sections:
        return links

    def tokens(s):
        return {
            t for t in _re_n2s.findall(r"[a-z0-9à-ÿ]{3,}", str(s or "").lower())
        }

    sec_tokens = []
    for sec in sections:
        sec = _as_dict(sec)
        sec_tokens.append(tokens(sec.get("title", "")))

    for n in nodes:
        n = _as_dict(n)
        nid = str(n.get("id") or "")
        if not nid:
            continue
        nt = tokens(n.get("label", ""))
        if not nt:
            continue
        # Score by shared meaningful tokens; require at least 1 shared token.
        best, best_score = None, 0
        for idx, st in enumerate(sec_tokens):
            shared = len(nt & st)
            if shared > best_score:
                best_score = shared
                best = idx
        if best is not None and best_score >= 1:
            links[nid] = f"#sec-{best + 1:02d}"
    return links


def _dup_of_overview(v, ov):
    """Detect if a visual is a duplicate of the overview flowchart (>60% label overlap)."""
    v = _as_dict(v)
    ov = _as_dict(ov)
    if v.get("type") != "flowchart" or not ov:
        return False
    a = {n.get("label", "").lower().strip() for n in (ov.get("nodes") or [])}
    b = {n.get("label", "").lower().strip() for n in _as_dict(v.get("spec", {})).get("nodes", [])}
    return len(b & a) / max(1, len(b)) > 0.6


def _detect_result_lang(result):
    """Determine the deliverable language from the title (which preserves the
    source document's language) using the same deterministic stopword ratio."""
    title = str(result.get("title") or "")
    if not title:
        return "fr"
    import re as _re_lang
    words = _re_lang.findall(r"[a-zA-Zà-ÿÀ-Ý]+", title.lower())
    fr = sum(1 for w in words if w in _FR_CHROME_STOP)
    en = sum(1 for w in words if w in _EN_CHROME_STOP)
    return "en" if en > fr else "fr"


def render_folio(result, detail="full"):
    """Single-pass folio builder. Returns (pages, dropped_visuals, mermaid_failed).
    Hard cap: total pages never exceeds CAPS['max_total_pages'].

    detail: 'full' (all nodes), 'balanced' (<=12 overview nodes), or
    'simplified' (<=7 overview nodes). Prunes the overview flowchart so the
    diagram stays clean and readable for a given audience.
    """
    result = _as_dict(result)
    mode = result.get("mode", "contract")
    lang = _detect_result_lang(result)
    if mode == "concept":
        return [_concept_page(result, lang)], [], False

    _OVERVIEW_NODE_CAP = {"full": None, "balanced": 12, "simplified": 7}
    max_nodes = _OVERVIEW_NODE_CAP.get(detail, None)

    overview_spec = _as_dict(result.get("overview_flowchart"))
    # Deduplicate: drop any visual that's a near-duplicate of the overview
    visuals = [v for v in result.get("visuals", []) if not _dup_of_overview(v, overview_spec)]
    has_overview = bool(overview_spec and overview_spec.get("nodes"))

    # Budget: review(2) + overview(0|1) + visuals(<=2) <= max_total_pages(5)
    max_visual_pages = max(
        0, CAPS["max_total_pages"] - CAPS["review_pages"] - (1 if has_overview else 0)
    )
    packed_pages, dropped_visuals = pack_visuals(visuals, max_pages=max_visual_pages)

    # PRE-COMPUTE total pages BEFORE building review — this is what makes
    # page numbering deterministic (1 pass, no rebuild)
    review_count_estimate = CAPS["review_pages"]  # governor cap
    total_pages_estimate = review_count_estimate + (1 if has_overview else 0) + len(packed_pages)

    # Footnote text for last page if anything was/will be dropped
    footnote_parts = []
    if dropped_visuals:
        footnote_parts.append(
            _l10n(lang, "visuels_omis", items=", ".join(_as_dict(v).get("type", "?") for v in dropped_visuals[:5]))
        )
    # We pre-build with estimate; actual page count may be less if review is short.
    # Compute total_pages conservatively (cap at estimate).
    total_pages = total_pages_estimate

    # 1. Build review pages FIRST with the pre-computed total
    review_pages, dropped_sections = _build_review_pages(
        result, total_pages=total_pages, footnote_text=None, lang=lang  # footnote only on final page
    )

    # Recompute actual total now that review pages are known
    actual_total = len(review_pages) + (1 if has_overview else 0) + len(packed_pages)
    # If review came in SHORTER than the estimate, we must rebuild review chrome
    # (page footers show page/total). Rebuild review with correct total.
    if actual_total != total_pages:
        total_pages = actual_total
        review_pages, dropped_sections = _build_review_pages(
            result, total_pages=total_pages, footnote_text=None, lang=lang
        )

    # Append dropped sections to footnote
    if dropped_sections:
        footnote_parts.insert(0, _l10n(lang, "sections_omises", items=", ".join(dropped_sections[:3])))
    footnote_text = None
    if footnote_parts:
        footnote_text = " · ".join(footnote_parts) + _l10n(lang, "consultables")

    # 2. Rebuild the LAST page with footnote if needed
    pages = list(review_pages)
    last_idx = total_pages - 1

    # If last page is the last review page, rebuild with footnote. Otherwise
    # the overview/visuals page will carry it. Since review visuals are added
    # AFTER, compute which page index equals total_pages:
    # Map overview nodes to section anchors so the diagram is clickable in the
    # interactive web view (links are inert but harmless in PDF export).
    node_links = _node_to_section_links(
        _as_dict(overview_spec).get("nodes", []), result.get("sections", [])
    )
    if has_overview:
        overview_page_idx = len(review_pages)  # 0-indexed position of overview
        # Append overview
        is_last_overview = (overview_page_idx == total_pages - 1)
        pages.append(_build_overview_page(
            overview_spec,
            page=overview_page_idx + 1,
            total=total_pages,
            footnote_text=footnote_text if is_last_overview else None,
            node_links=node_links,
            lang=lang,
            max_nodes=max_nodes,
        ))
    for i, packed in enumerate(packed_pages):
        page_num = len(review_pages) + (1 if has_overview else 0) + i + 1
        is_last = (page_num == total_pages)
        pages.append(_build_visuals_page(
            packed, page=page_num, total=total_pages,
            footnote_text=footnote_text if is_last else None,
            lang=lang,
        ))

    # If last page overall is a review page (no overview, no visuals), rebuild it with footnote
    if not has_overview and not packed_pages and footnote_text and pages:
        # Rebuild the last review page: rerun review builder with footnote on last page
        review_pages, dropped_sections = _build_review_pages(
            result, total_pages=total_pages, footnote_text=footnote_text, lang=lang
        )
        pages = list(review_pages)

    # HARD CAP: never exceed the governor limit
    if len(pages) > CAPS["max_total_pages"]:
        # Truncate visuals from the end (review + overview are required)
        pages = pages[:CAPS["max_total_pages"]]

    return pages, dropped_visuals, False




def _concept_page(result, lang="fr"):
    title = result.get("title", "Notion juridique")
    subtitle = _l10n(lang, "subtitle")
    els = _page_chrome(title, subtitle, plate_label=_l10n(lang, "concept_plate"), page=1, total=1, lang=lang)
    y = USABLE_Y_TOP
    expl = result.get("concept_explanation") or result.get("summary") or ""
    lines = _wrap(expl, 14, CW - 40)
    h = 50 + 20 * len(lines)
    els.append(_rect(MG, y, CW, h, rx=12, fill=P["card"], stroke=P["edge"]))
    els.append(_t(MG + 20, y + 26, _l10n(lang, "en_clair"), 12, P["law"], bold=True))
    for i, ln in enumerate(lines):
        els.append(_t(MG + 20, y + 46 + 20 * i, ln, 14, P["body"]))
    y += h + 26
    kps = result.get("key_points", [])[:6]
    if kps:
        els.append(_t(MG, y, _l10n(lang, "points_cles"), 12, P["law"], bold=True))
        y += 22
        for kp in kps:
            els.append(f'<circle cx="{MG+5}" cy="{y-4}" r="3" fill="{P["law"]}"/>')
            els.append(_t(MG + 15, y, _wrap(kp, 13, CW - 20)[0], 13, P["body"]))
            y += 22
        y += 10
    arts = result.get("related_articles", [])[:4]
    if arts:
        els.append(_t(MG, y, _l10n(lang, "fondements"), 12, P["law"], bold=True))
        y += 22
        for a in arts:
            txt = f"{a.get('code', '')} \u00b7 article {a.get('article', '')}" if a.get("code") else f"article {a.get('article', '')}"
            els.append(_t(MG + 4, y, txt, 12, P["law"], SERIF, italic=True))
            y += 20
    vis = result.get("visual")
    if vis:
        h, rendered = _probe(vis)
        if h and y + h + 30 < USABLE_Y_BOT:
            label = vis.get("type", "diagramme").replace("_", " ").upper()
            els.append(_t(MG, y, _l10n(lang, "diagram", label=label), 12, P["law"], bold=True))
            y += 20
            els.append(f'<g transform="translate(0,{y})">{rendered}</g>')
    return _assemble(els)

# ── Legacy ─────────────────────────────────────────────────────────────
def render_a4_plate(result):
    pages, _, _ = render_folio(result)
    return pages[0] if pages else _assemble(_page_chrome("Erreur", ""))

def render_visual(visual):
    h, rendered = _probe(visual) or (0, "")
    if not rendered:
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200"></svg>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {A4_W} {max(240, h+40)}">'
            f'{DEFS}<rect width="{A4_W}" height="{max(240,h+40)}" fill="{P["bg"]}"/>'
            f'<g transform="translate({MG},20)">{rendered}</g></svg>')
