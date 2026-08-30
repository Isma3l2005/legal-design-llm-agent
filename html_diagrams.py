"""
HTML diagram renderer — SVG inline in the diagram-design style.

Produces self-contained inline SVG diagrams (flowchart, timeline, risk matrix,
checklist, table, waterfall, tree, layers, pyramid, quadrant, state, process,
swimlane, gantt, nested) following the diagram-design design system:

  - Shape carries type (oval = start/end, rectangle = step, diamond = decision)
  - One accent (navy) reserved for 1-2 focal elements
  - Mono sublabels under node names
  - Masked, all-caps arrow labels with a gap above the line
  - 4px grid, 1px hairlines, no shadows
  - Legend strip at the bottom

Fonts: system fallbacks by default (light). Optionally embed Geist/Geist Mono
as base64 @font-face for an exact match (heavier file).
"""
import re
import xml.sax.saxutils as _xu

# ── Palette (diagram-design roles, navy accent for legal) ───────────────
PAPER = "#F7F6F2"
INK = "#1A1D21"
MUTED = "#5A6472"
ACCENT = "#1F3A5F"   # deep law navy (replaces diagram-design's tangerine)
ACCENT_TINT = "#EEF2F7"
RULE = "#E4E2DC"
BAD = "#9B1C1C"
OK = "#166534"
WARN = "#5D6C7E"

SANS = "'Inter', -apple-system, 'Helvetica Neue', 'Segoe UI', Arial, sans-serif"
MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"
SERIF = "'New York', 'Charter', Georgia, serif"


def _e(s):
    return _xu.escape(str(s or ""), {'"': "&quot;", "'": "&apos;"})


def _t(x, y, s, fs, fill, fam=SANS, bold=False, anchor=None, ls=None):
    a = f' x="{x}" y="{y}" font-family="{fam}" font-size="{fs}" fill="{fill}"'
    if bold:
        a += ' font-weight="600"'
    if anchor:
        a += f' text-anchor="{anchor}"'
    if ls:
        a += f' letter-spacing="{ls}"'
    return f"<text{a}>{_e(s)}</text>"


def _rect(x, y, w, h, rx=0, fill=None, stroke=None, sw=1):
    fill = fill or "#FFFFFF"
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"'
    if stroke:
        s += f' stroke="{stroke}" stroke-width="{sw}"'
    return s + "/>"


def _line(x1, y1, x2, y2, stroke=MUTED, sw=1):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{sw}"/>'


def _polygon(points, fill="#FFFFFF", stroke=INK, sw=1):
    return f'<polygon points="{points}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'


def _arrow_label(x, y, text, fs=8, fill=MUTED, gap=8):
    """Masked, all-caps arrow label with a gap above the line."""
    text = str(text or "").upper()
    if not text:
        return ""
    w = max(20, len(text) * (fs * 0.62) + 8)
    h = fs + 4
    mask_y = y - h - gap
    els = [_rect(x - w // 2, mask_y, w, h, rx=2, fill=PAPER)]
    els.append(_t(x, mask_y + h - 3, text, fs, fill, fam=MONO, bold=True, anchor="middle", ls="0.06em"))
    return "".join(els)


def _defs(uid):
    return (
        f'<defs><marker id="arr{uid}" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{MUTED}"/></marker>'
        f'<marker id="arrA{uid}" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{ACCENT}"/></marker></defs>'
    )


def _svg(uid, w, h, body):
    return (
        f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" '
        f'role="img" aria-label="diagram" style="width:100%;height:auto;display:block">'
        f'{_defs(uid)}<rect width="{w}" height="{h}" fill="{PAPER}"/>{body}</svg>'
    )


# ── Flowchart / decision tree ───────────────────────────────────────────
def _fc(spec, uid):
    nodes = (spec.get("nodes") or [])[:9]
    edges = (spec.get("edges") or [])[:12]
    if not nodes:
        return ""
    by_id = {str(n.get("id")): n for n in nodes}
    # layers via longest path
    children = {str(n.get("id")): [] for n in nodes}
    for e in edges:
        a = str(e.get("from") or e.get("from_node") or "")
        b = str(e.get("to") or e.get("to_node") or "")
        if a in children and b in children:
            children[a].append(b)
    layer = {}
    def assign(nid):
        if nid in layer:
            return layer[nid]
        layer[nid] = 0
        for e in edges:
            if str(e.get("to") or e.get("to_node") or "") == nid:
                src = str(e.get("from") or e.get("from_node") or "")
                layer[nid] = max(layer[nid], assign(src) + 1)
        return layer[nid]
    for n in nodes:
        assign(str(n.get("id")))
    by_layer = {}
    for nid, lv in layer.items():
        by_layer.setdefault(lv, []).append(nid)
    maxlayer = max(layer.values()) if layer else 0

    BW, BH, GX, GY = 160, 48, 40, 60
    pos = {}
    for lv in range(maxlayer + 1):
        ns = by_layer.get(lv, [])
        n = len(ns)
        bw = min(BW, (700 - (n - 1) * GX) // n) if n else BW
        total = n * bw + (n - 1) * GX
        x0 = (800 - total) // 2
        for i, nid in enumerate(ns):
            pos[nid] = (x0 + i * (bw + GX), lv * (BH + GY), bw)

    els = []
    # arrows first (behind nodes)
    for e in edges:
        a = str(e.get("from") or e.get("from_node") or "")
        b = str(e.get("to") or e.get("to_node") or "")
        if a not in pos or b not in pos:
            continue
        x1, y1, w1 = pos[a]
        x2, y2, w2 = pos[b]
        sx, sy = x1 + w1 // 2, y1 + BH
        tx, ty = x2 + w2 // 2, y2
        ym = sy + (ty - sy) // 2 if ty > sy else sy + 22
        els.append(
            f'<path d="M {sx} {sy} L {sx} {ym} L {tx} {ym} L {tx} {ty}" '
            f'fill="none" stroke="{MUTED}" stroke-width="1" marker-end="url(#arr{uid})"/>'
        )
        if e.get("label"):
            els.append(_arrow_label((sx + tx) // 2, ym, e["label"], fill=MUTED))

    # nodes
    for nid, (x, y, w) in pos.items():
        n = by_id.get(nid, {})
        role = n.get("role", "action")
        label = n.get("label", nid)
        if role == "question":
            # diamond
            cx, cy = x + w // 2, y + BH // 2
            pts = f"{cx},{y} {x + w},{cy} {cx},{y + BH} {x},{cy}"
            els.append(_polygon(pts, fill="#FFFFFF", stroke=INK, sw=1))
            els.append(_t(cx, cy + 4, _e(label), 11, INK, bold=True, anchor="middle"))
        elif role in ("party", "outcome"):
            # oval (start/end) — focal accent for outcome
            fill = ACCENT_TINT if role == "outcome" else "rgba(26,29,33,0.03)"
            stroke = ACCENT if role == "outcome" else "rgba(26,29,33,0.30)"
            els.append(_rect(x, y, w, BH, rx=24, fill=fill, stroke=stroke, sw=1))
            els.append(_t(x + w // 2, y + 24, _e(label), 12, INK, bold=True, anchor="middle"))
            els.append(_t(x + w // 2, y + 38, _e(n.get("sub", "")), 9, MUTED, fam=MONO, anchor="middle"))
        else:
            # rectangle step
            els.append(_rect(x, y, w, BH, rx=6, fill="#FFFFFF", stroke=INK, sw=1))
            els.append(_t(x + w // 2, y + 24, _e(label), 12, INK, bold=True, anchor="middle"))
            if n.get("sub"):
                els.append(_t(x + w // 2, y + 38, _e(n["sub"]), 9, MUTED, fam=MONO, anchor="middle"))

    h = (maxlayer + 1) * (BH + GY) + 20
    return _svg(uid, 800, h, "".join(els))


# ── Timeline ────────────────────────────────────────────────────────────
def _tl(spec, uid):
    ms = (spec.get("milestones") or [])[:10]
    if not ms:
        return ""
    n = len(ms)
    x0, x1 = 60, 740
    step = (x1 - x0) / (n - 1) if n > 1 else 0
    els = [_line(x0, 60, x1, 60, stroke=MUTED, sw=1)]
    for i, m in enumerate(ms):
        x = x0 if n == 1 else x0 + i * step
        st = m.get("status", "future")
        if st == "past":
            fill, stroke = ACCENT, ACCENT
        elif st == "current":
            fill, stroke = WARN, WARN
        else:
            fill, stroke = PAPER, ACCENT
        els.append(f'<circle cx="{x}" cy="60" r="6" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
        els.append(_t(x, 84, _e(m.get("date", "")), 10, INK, bold=True, anchor="middle"))
        els.append(_t(x, 100, _e(m.get("label", "")), 9, MUTED, anchor="middle"))
    return _svg(uid, 800, 130, "".join(els))


# ── Risk matrix ────────────────────────────────────────────────────────
def _rm(spec, uid):
    risks = (spec.get("risks") or [])[:9]
    if not risks:
        return ""
    buckets = {"low": [], "medium": [], "high": []}
    for r in risks:
        buckets.setdefault(r.get("level", "medium"), []).append(r)
    cw = 220
    els = []
    for i, (lv, label) in enumerate([("low", "Faible"), ("medium", "Modéré"), ("high", "Élevé")]):
        x = 40 + i * (cw + 20)
        col = ACCENT if lv == "high" else WARN if lv == "medium" else MUTED
        els.append(_rect(x, 20, cw, 28, rx=6, fill=col))
        els.append(_t(x + cw // 2, 38, label, 12, "#FFFFFF", bold=True, anchor="middle"))
        yy = 60
        for r in buckets.get(lv, []):
            els.append(_rect(x, yy, cw, 60, rx=6, fill="#FFFFFF", stroke=RULE, sw=1))
            els.append(_t(x + 12, yy + 20, _e(r.get("concept", "")), 11, INK, bold=True))
            if r.get("description"):
                els.append(_t(x + 12, yy + 36, _e(r["description"][:40]), 9, MUTED))
            if r.get("deadline"):
                els.append(_t(x + 12, yy + 50, _e(r["deadline"]), 9, WARN, fam=MONO))
            yy += 68
    return _svg(uid, 800, yy + 20, "".join(els))


# ── Checklist ───────────────────────────────────────────────────────────
def _ck(spec, uid):
    items = (spec.get("items") or [])[:9]
    if not items:
        return ""
    els = []
    yy = 20
    for it in items:
        checked = it.get("checked")
        box_fill = OK if checked else "#FFFFFF"
        box_stroke = OK if checked else RULE
        els.append(_rect(40, yy, 20, 20, rx=4, fill=box_fill, stroke=box_stroke, sw=1))
        if checked:
            els.append(f'<path d="M 44 {yy+10} L 48 {yy+14} L 56 {yy+6}" stroke="#FFFFFF" stroke-width="2" fill="none"/>')
        els.append(_t(72, yy + 15, _e(it.get("label", "")), 12, INK))
        if it.get("deadline"):
            els.append(_t(740, yy + 15, _e(it["deadline"]), 10, WARN, fam=MONO, anchor="end"))
        yy += 32
    return _svg(uid, 800, yy + 10, "".join(els))


# ── Table ───────────────────────────────────────────────────────────────
def _tb(spec, uid):
    hd = spec.get("headers") or []
    rows = (spec.get("rows") or [])[:10]
    if not hd:
        return ""
    nc = len(hd)
    cw = 700 // nc
    els = []
    els.append(_rect(50, 20, nc * cw, 28, rx=4, fill=INK))
    for i, h in enumerate(hd):
        els.append(_t(50 + i * cw + 10, 38, _e(h), 11, "#F0EEE2", bold=True))
    yy = 48
    for ri, r in enumerate(rows):
        rh = 30
        els.append(_rect(50, yy, nc * cw, rh, rx=0, fill="#FFFFFF" if ri % 2 == 0 else ACCENT_TINT))
        for i, c in enumerate(r[:nc]):
            els.append(_t(50 + i * cw + 10, yy + 20, _e(c), 11, INK))
        yy += rh
    return _svg(uid, 800, yy + 10, "".join(els))


# ── Waterfall ───────────────────────────────────────────────────────────
def _wf(spec, uid):
    bars = (spec.get("bars") or [])[:9]
    if not bars or not all(isinstance(b.get("value"), (int, float)) for b in bars):
        return ""
    mx = max(abs(b.get("value", 0)) for b in bars) or 1
    bw = 60
    els = []
    base_y = 200
    for i, b in enumerate(bars):
        x = 60 + i * (bw + 20)
        val = b.get("value", 0)
        h = max(4, abs(val) / mx * 160)
        kind = b.get("type", "neutral")
        col = {"base": ACCENT, "positive": OK, "negative": BAD, "total": INK, "neutral": WARN}.get(kind, WARN)
        if val < 0:
            els.append(_rect(x, base_y, bw, h, rx=4, fill=col))
            els.append(_t(x + bw // 2, base_y + h + 16, f"-{abs(val):.0f}", 10, BAD, bold=True, anchor="middle"))
        else:
            els.append(_rect(x, base_y - h, bw, h, rx=4, fill=col))
            els.append(_t(x + bw // 2, base_y - h - 6, f"{val:.0f}", 10, col, bold=True, anchor="middle"))
        els.append(_t(x + bw // 2, base_y + 34, _e(b.get("label", "")), 9, MUTED, anchor="middle"))
    els.append(_line(40, base_y, 760, base_y, stroke=RULE, sw=1))
    return _svg(uid, 800, 260, "".join(els))


# ── Tree / layers / pyramid / quadrant / state / process / swimlane / gantt / nested ──
def _tree(spec, uid):
    nodes = (spec.get("nodes") or [])[:9]
    if not nodes:
        return ""
    by_parent = {}
    for n in nodes:
        by_parent.setdefault(n.get("parent"), []).append(n)
    roots = by_parent.pop(None, []) or by_parent.pop("", [])
    if not roots:
        roots = [nodes[0]]
    els = []
    def place(n, x, y):
        els.append(_rect(x, y, 160, 40, rx=6, fill="#FFFFFF", stroke=INK, sw=1))
        els.append(_t(x + 80, y + 24, _e(n.get("label", "")), 11, INK, bold=True, anchor="middle"))
        kids = by_parent.get(n.get("id"), [])[:4]
        if kids:
            kx = x - (len(kids) - 1) * 90
            for k in kids:
                els.append(_line(x + 80, y + 40, kx + 80, y + 60, stroke=MUTED, sw=1))
                place(k, kx, y + 60)
                kx += 180
    place(roots[0], 320, 20)
    return _svg(uid, 800, 260, "".join(els))


def _layers(spec, uid):
    layers = (spec.get("layers") or [])[:8]
    if not layers:
        return ""
    els = []
    yy = 20
    for i, l in enumerate(layers):
        accent = l.get("accent") or (i == 0)
        fill = ACCENT if accent else "#FFFFFF"
        text_col = "#FFFFFF" if accent else INK
        els.append(_rect(60, yy, 680, 44, rx=6, fill=fill, stroke=RULE, sw=1))
        els.append(_t(80, yy + 24, _e(l.get("label", "")), 12, text_col, bold=accent))
        if l.get("sub"):
            els.append(_t(720, yy + 24, _e(l["sub"]), 9, MUTED if not accent else "#D9D5CC", fam=MONO, anchor="end"))
        yy += 52
    return _svg(uid, 800, yy + 10, "".join(els))


def _pyramid(spec, uid):
    levels = (spec.get("levels") or [])[:6]
    if not levels:
        return ""
    els = []
    yy = 20
    n = len(levels)
    for i, lv in enumerate(levels):
        w = 680 * (1 - 0.12 * i)
        x = 60 + (680 - w) // 2
        accent = lv.get("accent") or (i == 0)
        fill = ACCENT if accent else "#FFFFFF"
        text_col = "#FFFFFF" if accent else INK
        els.append(_rect(x, yy, w, 40, rx=4, fill=fill, stroke=RULE, sw=1))
        els.append(_t(x + w // 2, yy + 24, _e(lv.get("label", "")), 11, text_col, bold=accent, anchor="middle"))
        yy += 48
    return _svg(uid, 800, yy + 10, "".join(els))


def _quadrant(spec, uid):
    qs = (spec.get("quadrants") or [])[:4]
    if not qs:
        return ""
    els = []
    qw, qh = 320, 120
    for i, q in enumerate(qs[:4]):
        x = 60 + (i % 2) * (qw + 20)
        y = 20 + (i // 2) * (qh + 20)
        accent = q.get("accent")
        fill = ACCENT if accent else "#FFFFFF"
        text_col = "#FFFFFF" if accent else INK
        els.append(_rect(x, y, qw, qh, rx=8, fill=fill, stroke=RULE, sw=1))
        els.append(_t(x + 16, y + 24, _e(q.get("label", "")), 12, text_col, bold=accent))
        if q.get("desc"):
            els.append(_t(x + 16, y + 48, _e(q["desc"][:40]), 9, MUTED if not accent else "#D9D5CC"))
    for it in (spec.get("items") or [])[:8]:
        px = 60 + it.get("x", 0.5) * (2 * qw + 20)
        py = 20 + it.get("y", 0.5) * (2 * qh + 20)
        els.append(f'<circle cx="{px}" cy="{py}" r="4" fill="{ACCENT}"/>')
        els.append(_t(px + 8, py + 4, _e(it.get("label", "")), 9, INK))
    return _svg(uid, 800, 2 * qh + 40, "".join(els))


def _state(spec, uid):
    states = (spec.get("states") or [])[:8]
    if not states:
        return ""
    els = []
    BW, BH, GX = 150, 44, 30
    n = len(states)
    total = n * BW + (n - 1) * GX
    x0 = (800 - total) // 2
    y = 20
    for i, s in enumerate(states):
        x = x0 + i * (BW + GX)
        initial = s.get("initial")
        fill = ACCENT if initial else "#FFFFFF"
        text_col = "#FFFFFF" if initial else INK
        els.append(_rect(x, y, BW, BH, rx=20 if (initial or s.get("final")) else 6, fill=fill, stroke=INK, sw=1))
        els.append(_t(x + BW // 2, y + 24, _e(s.get("label", "")), 11, text_col, bold=initial, anchor="middle"))
    for t in (spec.get("transitions") or [])[:12]:
        a = next((i for i, s in enumerate(states) if s.get("id") == t.get("from")), None)
        b = next((i for i, s in enumerate(states) if s.get("id") == t.get("to")), None)
        if a is None or b is None:
            continue
        x1 = x0 + a * (BW + GX) + BW
        x2 = x0 + b * (BW + GX)
        ym = y + BH + 20
        els.append(_line(x1, y + BH, x1, ym, stroke=MUTED, sw=1))
        els.append(_line(x1, ym, x2, ym, stroke=MUTED, sw=1))
        els.append(_line(x2, ym, x2, y + BH, stroke=MUTED, sw=1, ))
        if t.get("label"):
            els.append(_arrow_label((x1 + x2) // 2, ym, t["label"], fill=MUTED))
    return _svg(uid, 800, y + BH + 40, "".join(els))


def _process(spec, uid):
    steps = (spec.get("steps") or [])[:8]
    if not steps:
        return ""
    els = []
    BW, BH, GX = 150, 44, 30
    n = len(steps)
    total = n * BW + (n - 1) * GX
    x0 = (800 - total) // 2
    y = 20
    for i, s in enumerate(steps):
        x = x0 + i * (BW + GX)
        accent = s.get("accent")
        fill = ACCENT if accent else "#FFFFFF"
        text_col = "#FFFFFF" if accent else INK
        els.append(_rect(x, y, BW, BH, rx=6, fill=fill, stroke=INK, sw=1))
        els.append(_t(x + BW // 2, y + 20, _e(s.get("label", "")), 11, text_col, bold=accent, anchor="middle"))
        if s.get("actor"):
            els.append(_t(x + BW // 2, y + 36, _e(s["actor"]), 9, MUTED if not accent else "#D9D5CC", fam=MONO, anchor="middle"))
        if i < n - 1:
            els.append(_line(x + BW, y + BH // 2, x + BW + GX, y + BH // 2, stroke=MUTED, sw=1))
    return _svg(uid, 800, y + BH + 20, "".join(els))


def _swimlane(spec, uid):
    lanes = (spec.get("lanes") or [])[:4]
    if not lanes:
        return ""
    els = []
    lane_h = 60
    y = 20
    for li, lane in enumerate(lanes):
        els.append(_rect(40, y, 100, lane_h, rx=6, fill=ACCENT_TINT, stroke=RULE, sw=1))
        els.append(_t(90, y + lane_h // 2, _e(lane.get("name", "")), 11, INK, bold=True, anchor="middle"))
        steps = (lane.get("steps") or [])[:4]
        sx = 160
        for si, s in enumerate(steps):
            w = 120
            accent = s.get("accent")
            fill = ACCENT if accent else "#FFFFFF"
            text_col = "#FFFFFF" if accent else INK
            els.append(_rect(sx, y + 8, w, lane_h - 16, rx=6, fill=fill, stroke=RULE, sw=1))
            els.append(_t(sx + w // 2, y + lane_h // 2, _e(s.get("label", "")), 10, text_col, bold=accent, anchor="middle"))
            if si < len(steps) - 1:
                els.append(_line(sx + w, y + lane_h // 2, sx + w + 16, y + lane_h // 2, stroke=MUTED, sw=1))
            sx += w + 16
        y += lane_h + 8
    return _svg(uid, 800, y + 10, "".join(els))


def _gantt(spec, uid):
    tasks = (spec.get("tasks") or [])[:8]
    if not tasks:
        return ""
    els = []
    row_h = 36
    label_w = 200
    chart_w = 500
    y = 20
    for i, t in enumerate(tasks):
        els.append(_t(40, y + 24, _e(t.get("label", "")), 11, INK))
        start = t.get("start", 0)
        dur = t.get("duration", 1)
        x = 40 + label_w + (start / 12) * chart_w
        w = max(8, (dur / 12) * chart_w)
        accent = t.get("accent")
        fill = ACCENT if accent else WARN
        els.append(_rect(x, y + 8, w, row_h - 16, rx=4, fill=fill))
        y += row_h
    return _svg(uid, 800, y + 10, "".join(els))


def _nested(spec, uid):
    groups = (spec.get("groups") or [])[:4]
    if not groups:
        return ""
    els = []
    y = 20
    for g in groups:
        items = (g.get("items") or [])[:4]
        gh = 20 + len(items) * 40 + 20
        els.append(_rect(40, y, 720, gh, rx=8, fill=ACCENT_TINT, stroke=RULE, sw=1))
        els.append(_t(56, y + 20, _e(g.get("label", "")), 12, INK, bold=True))
        iy = y + 36
        for it in items:
            accent = it.get("accent")
            fill = ACCENT if accent else "#FFFFFF"
            text_col = "#FFFFFF" if accent else INK
            els.append(_rect(56, iy, 688, 32, rx=6, fill=fill, stroke=RULE, sw=1))
            els.append(_t(72, iy + 20, _e(it.get("label", "")), 11, text_col, bold=accent))
            iy += 40
        y += gh + 12
    return _svg(uid, 800, y + 10, "".join(els))


def _org(spec, uid):
    """Org chart: entities with parent links. Flat (parallel parties, no
    parent) renders side-by-side; hierarchical delegates to _tree."""
    ents = (spec.get("entities") or [])[:9]
    if not ents:
        return ""
    roots = [e for e in ents if not e.get("parent")]
    children = [e for e in ents if e.get("parent")]
    role_col = {"buyer": ACCENT, "seller": OK, "target": WARN, "escrow": MUTED}
    if not children:
        # FLAT: parallel parties side by side (the common contract case).
        n = len(roots)
        gap = 20
        bw = min(160, (700 - (n - 1) * gap) // n)
        total_w = n * bw + (n - 1) * gap
        start_x = (800 - total_w) // 2
        els = []
        for i, r in enumerate(roots):
            x = start_x + i * (bw + gap)
            rc = role_col.get(r.get("role"), INK)
            els.append(_rect(x, 20, bw, 46, rx=8, fill="#FFFFFF", stroke=rc, sw=1))
            els.append(_t(x + bw // 2, 40, _e(r.get("name", r.get("id", ""))), 12, INK, bold=True, anchor="middle"))
            els.append(_t(x + bw // 2, 56, _e((r.get("role", "") or "").upper()), 9, rc, bold=True, anchor="middle"))
        return _svg(uid, 800, 90, "".join(els))
    # HIERARCHICAL: parent -> children, delegate to _tree.
    nodes = [{"id": e.get("id"), "label": e.get("name", e.get("id")),
              "parent": e.get("parent")} for e in ents]
    return _tree({"nodes": nodes}, uid)


def _om(spec, uid):
    """Obligation matrix (CLM): rows = obligations, status color-encoded."""
    rows = (spec.get("obligations") or [])[:9]
    if not rows:
        return ""
    headers = ["Débiteur", "Créancier", "Obligation", "Échéance", "État"]
    nc = 5
    cw = 700 // nc
    els = []
    els.append(_rect(50, 20, nc * cw, 28, rx=4, fill=INK))
    for i, h in enumerate(headers):
        els.append(_t(50 + i * cw + 10, 38, _e(h), 11, "#F0EEE2", bold=True))
    yy = 48
    status_col = {"done": OK, "complete": OK, "pending": WARN,
                  "active": WARN, "overdue": BAD}
    for ri, r in enumerate(rows):
        rh = 30
        els.append(_rect(50, yy, nc * cw, rh, rx=0,
                         fill="#FFFFFF" if ri % 2 == 0 else ACCENT_TINT))
        vals = [r.get("obligor", ""), r.get("obligee", ""), r.get("duty", ""),
                r.get("deadline", ""), r.get("status", "")]
        for i, c in enumerate(vals):
            if i == 4:
                st = str(c).strip().lower()
                col = status_col.get(st, MUTED)
                els.append(_t(50 + i * cw + 10, yy + 20, _e((c or "—").upper()[:12]), 10, col, bold=True))
            else:
                els.append(_t(50 + i * cw + 10, yy + 20, _e(c), 11, INK))
        yy += rh
    return _svg(uid, 800, yy + 10, "".join(els))


_REGISTRY = {
    "flowchart": _fc, "decision_tree": _fc, "timeline": _tl, "risk_matrix": _rm,
    "checklist": _ck, "table": _tb, "waterfall": _wf, "tree": _tree,
    "layers": _layers, "pyramid": _pyramid, "quadrant": _quadrant,
    "state": _state, "process": _process, "swimlane": _swimlane,
    "gantt": _gantt, "nested": _nested,
    "org_chart": _org, "obligation_matrix": _om,
}


def render_visual(visual, uid):
    """Render a single visual spec as inline SVG (diagram-design style)."""
    t = visual.get("type", "")
    fn = _REGISTRY.get(t)
    if not fn:
        return ""
    try:
        return fn(visual.get("spec") or {}, uid)
    except Exception:
        return ""
