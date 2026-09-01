# svg_renderer.py: deterministic A4 renderer
"""
Two modes:
  - "concept"  -> 1 page
  - "contract" -> folio <= 5 pages (review <=2, overview 1, visuals <=2)

Page governor:
  - LLM proposes ranked visuals + 1 mermaid overview (parsed to native spec)
  - Code probes, packs by HEIGHT, and caps the total
  - Anything that does not fit is dropped and footnoted
"""
import re
import base64
import urllib.request
import xml.sax.saxutils as _xu
from typing import List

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

# Outcome flavours in procedure (decision-tree) mode. Four distinct hues,
# because the legend is the reading key: red for prohibitions, navy for
# obligations, a muted green for rights/options, gray when the law imposes
# nothing. Obligation and right sharing navy made the legend useless; the
# lawyer's own sketch distinguishes interdiction from obligation. Gray alone
# still read as navy at border weight 2, so no_obligation borders are dashed
# as well (color + pattern = readable even in grayscale print).
_OUTCOME_KIND_COLORS = {
    "prohibition": P["bad"],
    "obligation": P["law"],
    "right": "#2F6B4F",
    "no_obligation": P["mute"],
}

CAPS = {
    "max_sections": 8, "max_visuals": 6,
    # Budget: review(3) + overview(0|1) + visuals(<=1) <= max_total_pages(5).
    # Content outranks decoration — observed live (2026-08-30): with review
    # capped at 2, a 7-section SPA folio silently DROPPED 4 of 7 sections
    # (57% of the analysis) to a footnote while diagrams kept two dedicated
    # pages. Sections carry the legal analysis; visuals support it.
    "review_pages": 3, "visual_pages": 1, "visuals_per_page": 3,
    "visual_items": 12, "mermaid_nodes": 14,    "max_total_pages": 5,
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
        "overview_legend": "renvoie à la section correspondante du folio — liens actifs dans la version interactive.",
        "lvl_low": "Faible",
        "lvl_medium": "Modéré",
        "lvl_high": "Élevé",
        "ref_basis": "Fondements juridiques : articles du corpus mobilisés pour cette analyse",
        "spec_vide": "(spec vide)",
        "dia_app": "Diagramme disponible dans l'application.",
        "sections_omises": "Sections omises : {items}",
        "visuels_omis": "Visuels omis : {items}",
        "consultables": " — consultables dans la version interactive.",
        "procedure_plate": "PROCÉDURE",
        "procedure_subtitle": "Arbre décisionnel — fondé sur les textes cités",
        "question_label": "QUESTION",
        "legend_title": "LÉGENDE",
        "leg_prohibition": "Interdiction",
        "leg_obligation": "Obligation",
        "leg_right": "Faculté",
        "leg_no_obligation": "Pas d'obligation",
        "citations_outcome": "FONDEMENTS PAR ISSUE",
        "notes_label": "RÉSERVES",
        "cites_verified": "Citations vérifiées par le pare-feu",
        "cites_failed": "CITATIONS NON VÉRIFIÉES — ne pas diffuser",
        "basis_label": "Fondement",
        "claim_unverified": "Affirmations non vérifiées",
        "facts_unsourced": "Faits du contrat énoncés sans référence de clause",
        "tag_partial": "Partiellement vérifié",
        "numbers_flagged": "{n} chiffre(s)/délai(s) à vérifier — voir la vue interactive",
        "template_warning": "MODÈLE NON REMPLI — {n} champs à compléter : document non signable en l'état",
        "regime_warning": "Régime applicable non couvert par le corpus ({regime}) — seules les règles de droit commun sont citées",
        "refusal_plate": "REFUS",
        "refusal_title": "Base juridique insuffisante",
        "refusal_subtitle": "Aucun article du corpus ne correspond à cette demande",
        "refusal_body": "Le livrable n'a pas été généré : présenter une analyse sans fondement retrouvé dans le corpus serait trompeur. Élargissez le corpus au droit applicable ou précisez la demande.",
        "refusal_hint": "Corpus actuel : droit français (Code civil, Code de commerce) et règlements MAR indexés.",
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
        "overview_legend": "links to the matching folio section — active in the interactive view.",
        "lvl_low": "Low",
        "lvl_medium": "Moderate",
        "lvl_high": "High",
        "ref_basis": "Legal basis: corpus articles underlying this analysis",
        "spec_vide": "(empty spec)",
        "dia_app": "Diagram available in the application.",
        "sections_omises": "Sections omitted: {items}",
        "visuels_omis": "Visuals omitted: {items}",
        "consultables": " — see the interactive version.",
        "procedure_plate": "PROCEDURE",
        "procedure_subtitle": "Decision tree — grounded in the cited texts",
        "question_label": "QUESTION",
        "legend_title": "LEGEND",
        "leg_prohibition": "Prohibition",
        "leg_obligation": "Obligation",
        "leg_right": "Right (option)",
        "leg_no_obligation": "No obligation",
        "citations_outcome": "LEGAL BASIS PER OUTCOME",
        "notes_label": "CAVEATS",
        "cites_verified": "Citations verified by the firewall",
        "cites_failed": "CITATIONS NOT VERIFIED — do not distribute",
        "basis_label": "Legal basis",
        "claim_unverified": "Claims not verified",
        "facts_unsourced": "Contract facts stated without a clause reference",
        "tag_partial": "Partially verified",
        "numbers_flagged": "{n} figure(s)/deadline(s) to verify — see the interactive view",
        "template_warning": "UNFILLED TEMPLATE — {n} fields to complete: not signable as is",
        "regime_warning": "Applicable regime not covered by the corpus ({regime}) — only common-law rules are cited",
        "refusal_plate": "REFUSAL",
        "refusal_title": "Insufficient legal basis",
        "refusal_subtitle": "No corpus article matches this request",
        "refusal_body": "No deliverable was generated: presenting an analysis with no basis found in the corpus would be misleading. Widen the corpus to the applicable law or rephrase the request.",
        "refusal_hint": "Current corpus: French law (Code civil, Code de commerce) plus indexed MAR regulations.",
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


_TRAILING_STOPWORDS = {
    # A title cut like "… DU CONTRAT POUR …" reads broken on a deliverable;
    # after cutting at a word boundary, drop dangling articles/prepositions.
    "de", "du", "des", "la", "le", "les", "et", "ou", "a", "au", "aux", "en",
    "d", "l", "pour", "par", "sur", "dans", "the", "of", "an", "and",
    "or", "to", "for", "in", "on", "at", "with",
}


def _strip_trailing_stopwords(cut):
    """Drop trailing punctuation and dangling articles/prepositions from a cut
    string ("… DU CONTRAT POUR" -> "… DU CONTRAT"). Loops so stacked stopwords
    ("pour de la") also go; terminates because each pass removes characters."""
    while cut:
        cut = cut.rstrip(" ,;:-–—/'…").rstrip()
        last = cut.rsplit(" ", 1)[-1].strip(" ,;:-–—/'").lower()
        if last in _TRAILING_STOPWORDS and " " in cut.strip():
            cut = cut.rsplit(" ", 1)[0]
        else:
            break
    return cut


def _sentence_excerpt(s, max_chars):
    """Bibliographic excerpt for the legal-basis strip: never a mid-sentence
    '…' (vision QA iteration_04 read ellipsized half-sentences as a printing
    bug). Keep whole sentences while they fit; if even the first exceeds the
    budget, fall back to a word cut, and mark the excerpt explicitly."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if len(s) <= max_chars:
        return s
    parts = re.split(r"(?<=[.;:!?])\s+", s)
    # "I." / "II." enumeration headers ended the kept excerpt at the numeral
    # ("art. L. 221-048 · I. […]" — a broken-looking citation). A bare roman
    # numeral is a heading, not a sentence: glue it to what follows.
    merged, k = [], 0
    while k < len(parts):
        if re.fullmatch(r"[IVX]{1,4}\.", parts[k]) and k + 1 < len(parts):
            merged.append(parts[k] + " " + parts[k + 1])
            k += 2
        else:
            merged.append(parts[k])
            k += 1
    parts = merged
    kept = ""
    for part in parts:
        cand = (kept + " " + part).strip()
        if len(cand) <= max_chars - 4:
            kept = cand
        else:
            break
    if not kept:
        # The article's first sentence itself overflows (common for statute
        # text) — fall back to whole CLAUSES; a comma-boundary cut with an
        # explicit excerpt mark reads as editorial, not truncated output.
        for clause in re.split(r"(?<=[,;])\s+", s):
            cand = (kept + " " + clause).strip()
            if len(cand) <= max_chars - 4:
                kept = cand
            else:
                break
    if kept:
        return kept + " [\u2026]"
    return _truncate(s, max_chars)


def _truncate(s, max_chars):
    """Hard-cap a string without slicing a word in half: cut at the last word
    boundary (single overlong words still get the hard cut), strip trailing
    punctuation and dangling stopwords, then close with an ellipsis."""
    s = _CTRL.sub(" ", str(s or "")).strip()
    if len(s) <= max_chars:
        return s
    if max_chars <= 1:
        return s[:max_chars]
    cut = s[:max_chars - 1]
    sp = cut.rfind(" ")
    if sp >= max_chars // 3:
        cut = cut[:sp]
    cut = _strip_trailing_stopwords(cut)
    if not cut:
        return s[:max_chars - 1] + "…"
    return cut + "…"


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
    if len(s) <= max_chars:
        return s
    # Cut at a word boundary when one exists near the cap: a mid-word cut
    # ("l'articl") reads as a rendering bug on a legal deliverable.
    cut = s.rfind(" ", int(max_chars * 0.6), max_chars + 1)
    return s[:cut] if cut > 0 else s[:max_chars]

def _warn_icon(cx, cy, fill, r=6.5):
    """Font-independent warning triangle. Vision QA (P4a iteration 01): the
    ⚠ codepoint rendered as a tofu box '□' in every cairo-resolved family —
    ~11 broken alert marks per folio, on the client's central honesty
    signal. Drawn shapes are immune to font coverage."""
    return (
        f'<path d="M {cx} {cy - r} L {cx + r * 0.95} {cy + r * 0.72} '
        f'L {cx - r * 0.95} {cy + r * 0.72} Z" fill="{fill}"/>'
        f'<text x="{cx}" y="{cy + r * 0.45}" font-family="{SANS}" '
        f'font-size="{r * 1.1}" font-weight="bold" fill="#FFFFFF" '
        f'text-anchor="middle">!</text>'
    )


def _ok_icon(cx, cy, stroke, r=6.5):
    """Drawn check mark — ✓ (U+2713) was tofu in the same rasterization."""
    return (f'<path d="M {cx - r * 0.7} {cy} L {cx - r * 0.15} {cy + r * 0.55} '
            f'L {cx + r * 0.75} {cy - r * 0.6}" stroke="{stroke}" '
            f'stroke-width="{r * 0.34}" fill="none" stroke-linecap="round" '
            f'stroke-linejoin="round"/>')


def _t(x, y, s, fs, fill, fam=SANS, bold=False, ls=None, anchor=None, italic=False):
    # ls= is accepted for backward compat but intentionally NOT emitted: SVG
    # letter-spacing breaks cairosvg's PDF text layer (each glyph placed
    # individually => unsearchable PDF). Use _spaced() in the caller instead.
    attrs = f' x="{x}" y="{y}" font-family="{fam}" font-size="{fs}" fill="{fill}"'
    if bold: attrs += ' font-weight="bold"'
    if anchor: attrs += f' text-anchor="{anchor}"'
    if italic: attrs += ' font-style="italic"'
    return f"<text{attrs}>{_e(s)}</text>"

def _rect(x, y, w, h, rx=0, fill=None, stroke=None, sw=0, dash=None):
    fill = fill or P["card"]
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"'
    if stroke:
        s += f' stroke="{stroke}" stroke-width="{sw or 1.5}"'
        if dash:
            s += f' stroke-dasharray="{dash}"'
    return s + "/>"

def _line(x1, y1, x2, y2, stroke=None, sw=1.5):
    stroke = stroke or P["rule"]
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{sw}"/>'

def _fleuron(x, y):
    r = f'<rect x="-3.2" y="-16" width="6.4" height="32" rx="3.2" fill="{P["fleur"]}"/>'
    return (f'<g transform="translate({x},{y})">{r}'
            f'{r[:-2]} transform="rotate(45)"/>'
            f'{r[:-2]} transform="rotate(90)"/>'
            f'{r[:-2]} transform="rotate(135)"/></g>')

# Width classes for the justification model (P5 fix: a uniform char count
# made narrow-char lines stretch with huge word gaps — "weird spacing").
# Approximate Helvetica metrics; the stretch is the small REMAINDER left
# after a measured line width, so gaps stay fine and even.
_CHAR_NARROW = set("iljtI.,;:'!|()[]f")
_CHAR_WIDE = set("mwMW@")


def _text_w(text, fs, fam=SANS):
    """Estimated rendered width of a string (px)."""
    narrow, wide = ("Georgia" in fam), False
    w = 0.0
    for c in str(text):
        if c == " ":
            w += 0.30 * fs
        elif c in _CHAR_NARROW:
            w += (0.36 if narrow else 0.335) * fs
        elif c in _CHAR_WIDE:
            w += 0.92 * fs
        elif c.isupper():
            w += (0.69 if narrow else 0.73) * fs
        else:
            w += (0.59 if narrow else 0.54) * fs
    return w


def _justify_words(line, fs, max_w, fam=SANS):
    """Word x-offsets (px) that stretch a line to the full measure — justified
    text, the typographic norm for an acte. The stretch is computed on
    MEASURED word widths (width classes), not char counts: the extra space
    per gap stays small and even. Returns None when the line must stay
    ragged: single word, line already at/over the measure, or a stretch that
    would exceed ~1.6 space widths per gap (a too-short line looks gappy —
    the user's "weird spacing")."""
    words = str(line).split()
    if len(words) < 2:
        return None
    space_w = 0.30 * fs
    gaps = len(words) - 1
    natural = sum(_text_w(w, fs, fam) for w in words) + space_w * gaps
    stretch = max_w - natural
    if stretch <= 0:
        return None
    per_gap = stretch / gaps
    if per_gap > 1.6 * space_w:
        return None
    out, cur = [], 0.0
    for w in words:
        out.append((w, cur))
        cur += _text_w(w, fs, fam) + space_w + per_gap
    return out


def _draw_justified(els, x0, y, line, fs, max_w, fill, fam=SANS, justify=True):
    """Draw one line, justified when possible (all but the last paragraph
    line — the caller passes justify=False there)."""
    xs = _justify_words(line, fs, max_w, fam) if justify else None
    if xs:
        for w, dx in xs:
            els.append(_t(x0 + dx, y, w, fs, fill))
    else:
        els.append(_t(x0, y, line, fs, fill))


def _wrap_footnote(text, fs, max_w):
    """Segment-aware wrap for the honesty footnote: its items are joined by
    ' · ' and must stay whole — a line that starts with an orphaned '· 3'
    (iteration_04, lgf_cns_01 p5) reads as a cut-off reference. Items longer
    than a line fall back to plain word wrap (inside the item only)."""
    char_w = fs * 0.55
    mc = max(8, int(max_w / char_w))
    items = [i.strip() for i in str(text or "").split(" · ") if i.strip()]
    lines, cur = [], ""
    for item in items:
        for piece in (_wrap(item, fs, max_w) or [""]):
            cand = f"{cur} · {piece}" if cur else piece
            if len(cand) <= mc:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = piece
    if cur:
        lines.append(cur)
    return lines


def _wrap(text, fs, max_w, fam=SANS):
    # Calibrated against rendered Helvetica (measured 2026-09-01: a 31-char
    # string at 14px spans 205px = 0.47px/char real). The old 0.55 left every
    # line visibly short of the right margin ("ne s'étend pas jusqu'à la
    # limite droite"). 0.50 stays a hair conservative: lines fill the
    # measure without ever overflowing it.
    char_w = fs * 0.55 if "Georgia" in fam else fs * 0.50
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


def _deorphan(lines):
    """Greedy wrap leaves widows: a lone "?" or one short word stranded on the
    last line ("... établissement financier / ?"). Pull the previous line's
    last word down so the final line always carries a real word."""
    if len(lines) < 2:
        return lines
    last = lines[-1].strip()
    if len(last.strip(" ?.;:!")) > 3:
        return lines
    prev_words = lines[-2].split()
    if len(prev_words) < 2:
        return lines
    word = prev_words.pop()
    lines[-2] = " ".join(prev_words)
    lines[-1] = f"{word} {last}".strip()
    return lines

DEFS = (f'<defs><marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" '
        f'markerWidth="6" markerHeight="6" orient="auto">'
        f'<path d="M0,0 L10,5 L0,10 Z" fill="{P["arrow"]}"/></marker></defs>')

# ── Page chrome ─────────────────────────────────────────────────────────
# ── Sentinel deprecated — no longer used ─────────────────────────────────────
# _PAGE_SENTINEL kept for backward compat but not used in render_folio
_PAGE_SENTINEL = "\u0001PAGE_NUM\u0001"

def _page_chrome(title, subtitle="", plate_label="", page=None, total=None, footnote_text=None, lang="fr", footnote_state=None):
    """Minimalist A4 chrome. No ornaments, one accent rule, sharp typography."""
    elems = [f'<rect width="{A4_W}" height="{A4_H}" fill="{P["bg"]}"/>']

    # Strong title: larger serif, all-caps, with a thin accent rule under it.
    # A legal page's title IS its subject — a truncated "RÉSOLUTION UNILATÉRALE
    # …" reads as a rendering bug to the lawyer receiving the document. So the
    # title shrinks to fit one line down to 22px, and if it still cannot fit,
    # it wraps to TWO full lines instead of being cut.
    title_w = CW - (170 if plate_label else 0)
    fs = 32
    while fs > 22 and len(_wrap(title, fs, title_w, fam=SERIF)) > 1:
        fs -= 2
    title_lines = _wrap(title, fs, title_w, fam=SERIF)
    two_line = len(title_lines) > 1
    if two_line:
        fs = 26
        while fs > 18 and len(_wrap(title, fs, title_w, fam=SERIF)) > 2:
            fs -= 2
        wrapped = _wrap(title, fs, title_w, fam=SERIF)
        two_line = len(wrapped) > 1
        title_lines = wrapped[:2]
        if len(wrapped) > 2:
            # even two lines cannot hold it: keep the cut, but never leave a
            # dangling preposition ("…DU CONTRAT POUR …" reads broken)
            title_lines[1] = _strip_trailing_stopwords(title_lines[1].rstrip()) + " …"
    max_title_chars = max(10, int(title_w / (fs * 0.55)))
    if two_line:
        # two-line header sits a touch higher so the subtitle keeps its
        # clearance above the content zone (USABLE_Y_TOP); the accent rule
        # and subtitle shift down with it — a rule landing on the subtitle's
        # ascenders reads as a strikethrough
        elems.append(_t(MG, 62, _truncate(title_lines[0], max_title_chars).upper(),
                        fs, P["ink"], SERIF, bold=True))
        elems.append(_t(MG, 90, _truncate(title_lines[1], max_title_chars).upper(),
                        fs, P["ink"], SERIF, bold=True))
        elems.append(_rect(MG, 106, 56, 3, rx=0, fill=P["law"]))
        sub_y = 132
    else:
        title_line = title_lines[0] if title_lines else ""
        elems.append(_t(MG, 74, _truncate(title_line, max_title_chars).upper(),
                        fs, P["ink"], SERIF, bold=True))
        elems.append(_rect(MG, 92, 56, 3, rx=0, fill=P["law"]))
        sub_y = 118

    if subtitle:
        elems.append(_t(MG, sub_y, _truncate(subtitle, 96), 13, P["body"], fam=SANS))

    # Plate label — uppercase, small, top-right, low-contrast
    if plate_label:
        elems.append(_t(A4_W - MG, 32, _spaced(plate_label.upper()), 9, P["mute"], SANS, bold=True, anchor="end"))

    # Hairline rule above footer area
    elems.append(_line(MG, 1020, MG + CW, 1020, stroke=P["rule"], sw=1))

    if footnote_text:
        # Leading state icon (drawn — the ⚠/✓ codepoints were tofu in cairo
        # rasterization), then the wrapped text from a reserved offset.
        # three lines max: y=996/1009/1022 still clears the footer (1044)
        lines = _wrap_footnote(footnote_text, 10, CW - (16 if footnote_state else 0))[:3]
        tx = MG + (16 if footnote_state else 0)
        for i, ln in enumerate(lines):
            elems.append(_t(tx, 996 + i * 13, _truncate(ln, 150 if not footnote_state else 146), 10, P["mute"], italic=True))
        if footnote_state == "warn":
            elems.append(_warn_icon(MG + 7, 992, P["bad"], r=5.5))
        elif footnote_state == "ok":
            elems.append(_ok_icon(MG + 7, 994, P["law"], r=6))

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
def _section_grounding(sec, lang):
    """Per-section grounding (P1): resolved article refs from the section's
    claims plus a support verdict. Returns (refs, mark, mark_color) where
    mark is None when nothing needs flagging. Claims carry schema fields set
    by the pipeline (cited refs + supported); legacy payloads have neither,
    and then no basis line renders at all."""
    claims = [c for c in (sec.get("claims") or []) if isinstance(c, dict)]
    if not claims:
        return [], None, None
    refs = []
    for claim in claims:
        for ref in (claim.get("cited") or []):
            if ref and ref not in refs:
                refs.append(ref)
    sourced = [c for c in claims if c.get("sources")]
    if sourced and all(c.get("supported") for c in sourced):
        mark, mark_color = None, None  # fully supported: the basis line says it quietly
    elif sourced and any(c.get("supported") for c in sourced):
        mark, mark_color = _l10n(lang, "tag_partial"), "#8A5A00"
    else:
        mark, mark_color = _l10n(lang, "claim_unverified"), P["bad"]
    return refs, mark, mark_color


def _draw_section(n, sec, y_start, lang="fr"):
    """Section with a sharp numbered marker bar (law-navy accent), quiet rule, tight text.
    With evidence-bound claims (P1), a serif italic basis line under the text
    shows the articles the section's claims actually cite, plus a visible mark
    when the grounding failed (nothing sourced / quotes unverified) — a folio
    that says 'non vérifié' is the refusal-page instinct extended to claims."""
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

    # Grounding refs from the verified claims (schema fields set by the
    # pipeline; absent on legacy payloads — then no basis line renders).
    claims = [c for c in (sec.get("claims") or []) if isinstance(c, dict)]
    cited_refs = []
    for claim in claims:
        for ref in (claim.get("cited") or []):
            if ref and ref not in cited_refs:
                cited_refs.append(ref)
    sourced_claims = [c for c in claims if c.get("sources")]
    # A downgraded RULE (P3 repair) is a legal effect whose verification
    # FAILED — it must keep the red alarm even though its sources were
    # stripped; a plain unsourced FACT is a restatement without a pinpoint —
    # a quiet gray note, never the alarm (alarm fatigue buries the signal).
    _failed = any(
        (c.get("repair") or {}).get("action") == "downgrade" for c in claims)
    if sourced_claims and all(c.get("supported") for c in sourced_claims):
        mark, mark_color = (None, None)
    elif sourced_claims and any(c.get("supported") for c in sourced_claims):
        mark, mark_color = (_l10n(lang, "tag_partial"), "#8A5A00")
    elif sourced_claims or _failed:
        mark, mark_color = (_l10n(lang, "claim_unverified"), P["bad"])
    elif claims:
        mark, mark_color = ("facts_quiet", P["mute"])
    else:
        mark, mark_color = (None, None)

    # Vision QA (iteration 03): legal references must never be cut by an
    # ellipsis — wrap the basis to two lines instead (height follows).
    basis_lines = _wrap(f"{' · '.join(cited_refs[:4])}", 10, CW)[:2] if cited_refs else []
    # quiet gray note: the section's claims are contract facts stated
    # WITHOUT a clause reference — information, not alarm (P5: the red flood
    # on unsourced facts buried the genuinely unverifiable rules)
    _quiet_facts = (mark == "facts_quiet")
    if _quiet_facts and not basis_lines:
        basis_lines = [_l10n(lang, "facts_unsourced")]
        basis_h = 14
    elif basis_lines:
        basis_h = 14 + 14 * len(basis_lines)
    else:
        basis_h = 0
    title_h = 28
    h = title_h + 16 * 1 + 18 * len(pl) + 6 + sum(len(l) for l in bl) * 20 + basis_h + 14
    # The folio numbers sections itself ("04 — …") — strip the model's own
    # leading numeral when it left one in the title ("4 – Durée" read as a
    # double "04 — 4 – Durée"). A bare leading number WITHOUT a separator
    # ("9 ans d'occupation") is content and stays.
    raw_title = re.sub(r"^\s*(?:article\s+)?\d+\s*[—–\-.:]+\s*", "",
                       str(sec.get("title", "")), flags=re.IGNORECASE)
    section_title = _truncate(f"{n:02d} — {raw_title or str(sec.get('title', ''))}", 64)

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
    if mark and mark != "facts_quiet":
        # Unverified / partial tag, right-aligned on the title line — drawn
        # warning triangle (the ⚠ codepoint was tofu in cairo).
        els.append(_t(MG + CW - 13, y_start + 11, _truncate(mark, 40), 10, mark_color,
                      bold=True, anchor="end"))
        els.append(_warn_icon(MG + CW - 6, y_start + 7, mark_color, r=5))
    yy = y_start + 36
    for i, ln in enumerate(pl):
        _draw_justified(els, MG, yy, ln, 13, CW - 20, P["body"],
                        justify=(i < len(pl) - 1))
        yy += 18
    yy += 4
    for kp_lines in bl:
        for j, ln in enumerate(kp_lines):
            if j == 0:
                # Sharp hyphens instead of dots
                els.append(_t(MG + 2, yy, "—", 11, P["law"], bold=True))
            els.append(_t(MG + 22, yy, ln, 12, P["body"]))
            yy += 20
    # Per-section legal basis: the articles the section's claims actually cite
    # (resolved from verified span ids) — real grounding, not pass-through.
    if basis_h:
        if _quiet_facts and not cited_refs:
            els.append(_t(MG + 2, yy + 12, basis_lines[0], 9.5, P["mute"],
                          italic=True))
        elif basis_lines:
            # wrapped, full references — no ellipsis on a legal citation
            els.append(_t(MG + 2, yy + 12, f"{_l10n(lang, 'basis_label')} — {basis_lines[0]}",
                          10, P["law"], SERIF, italic=True))
            for j, extra in enumerate(basis_lines[1:], start=1):
                els.append(_t(MG + 2, yy + 12 + 14 * j, extra,
                              10, P["law"], SERIF, italic=True))
        # P4b: the unverified verdict renders ONCE — the right-aligned title
        # tag (drawn above). The basis slot stays empty rather than repeat
        # the same alert under the bullets (iteration_04 vision QA: doubled
        # alert rows read as a rendering bug, not as honesty).
    return h, els


def _chip_meta(chip, lang):
    """Right-aligned tag for a risk chip: level word, plus deadline when set.
    The colored dot alone told the reader nothing; the word carries it."""
    lvl = chip.get("level", "medium")
    if lvl not in ("low", "medium", "high"):
        lvl = "medium"
    parts = [_l10n(lang, f"lvl_{lvl}")]
    dl = _label_clean(chip.get("deadline", "") or "", 40)
    if dl:
        parts.append(dl)
    return " · ".join(parts)


def _draw_risk_chips(chips, y_start, lang="fr"):
    """Risk chips as full-width rows — each label is shown in full, never
    truncated. A small accent dot + the label on one line, wrapped to 2 lines
    only if the label is genuinely longer than the content width, plus a
    level + deadline tag on the right edge. This keeps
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
        # Wrap the label, leaving the right ~170px zone for the meta tag
        lines = _wrap(lab, 12, CW - 200)[:2]
        # Draw a thin rule under each row for a clean, structured list
        els.append(_line(MG, yy + 20, MG + CW, yy + 20, stroke=P["rule"], sw=0.75))
        els.append(f'<circle cx="{MG + 6}" cy="{yy + 8}" r="3.4" fill="{accent}"/>')
        for j, ln in enumerate(lines):
            els.append(_t(MG + 20, yy + 12 + j * 16, ln, 12, P["ink"]))
        meta = _chip_meta(chip, lang)
        if meta:
            els.append(_t(MG + CW, yy + 12, meta, 10, accent, bold=(lvl == "high"), anchor="end"))
        yy += row_h + (16 if len(lines) > 1 else 0)
    height = yy - y_start + 6
    return height, els

# ── Typed SVG diagrams ──────────────────────────────────────────────────
def _dg_flowchart(spec, node_links=None):
    """Layered graph layout (simplified Sugiyama) with orthogonal routing.
    Defensive: accepts edges with 'from'/'to' OR 'from_node'/'to_node' keys.
    Drops edges referencing missing nodes; dedupes node ids.

    node_links: optional {node_id: href}. When a node has an entry, it is
    wrapped in an SVG <a> so the overview diagram can deep-link to a section
    in the interactive web view. PDF export is unaffected (cairosvg renders
    the anchor target but the SVG stays valid).
    """
    spec = _as_dict(spec)
    node_links = node_links or {}
    # visual_items caps CONTRACT-mode visual specs (tables, checklists...).
    # Decision trees legitimately carry up to 14 nodes (7 questions + their
    # outcomes); slicing them here silently amputated the tree's bottom rows
    # and orphaned every edge into them. _procedure_page passes _max_nodes.
    raw_nodes = (spec.get("nodes") or [])[:spec.get("_max_nodes", CAPS["visual_items"])]
    nodes, seen = [], set()
    for i, n in enumerate(raw_nodes):
        n = _as_dict(n)
        nid = str(n.get("id") or f"N{i}")
        if nid in seen:
            continue
        seen.add(nid)
        nodes.append({
            "id": nid,
            "label": n.get("label", nid),
            "role": n.get("role", "action"),
            # outcome flavour, used by procedure trees: prohibition / obligation
            # / right / no_obligation. Empty for ordinary flowcharts.
            "kind": n.get("kind", ""),
        })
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

    BW, BH, GX, GY = 180, 48, 30, 50
    # auto_height: grow each node to fit its full label (up to 4 lines) so the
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
        for idx, nid in enumerate(node_ids):
            conns = parents[nid] if neighbour_layer < layers.get(nid, 0) else children[nid]
            pos = [nb.index(c) for c in conns if c in nb]
            # A node with no neighbour in the adjacent layer (a leaf outcome)
            # has no pull: forcing bary 0 dragged every leaf to the left of
            # its layer and crossed it over real edges (a Q--Non edge then
            # visually pointed at the wrong box). Keep its current position.
            out.append((nid, sum(pos) / len(pos) if pos else float(idx)))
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
            # Same cap as the render pass below: the estimate drives layer
            # heights, so a shorter estimate would overlap tall nodes.
            label = _label_clean(node_map[nid].get("label", ""), 120)
            # Wrap at default width first to estimate line count; final text
            # is re-wrapped to the adaptive box width below (Step 3b).
            # Same cap as the render pass below — estimate and draw must
            # agree. 6 lines: a 4-line cap cut labels mid-phrase ("… non" /
            # "grave)" dropped) whenever the adaptive box narrowed.
            lines = _wrap(label, 11, BW - 20)[:6]
            if not lines:
                lines = [""]
            node_lines[nid] = lines
            # the estimate must reserve the detail line too, or the layer
            # height undershoots and tall boxes overlap their neighbours
            _nl_est = node_links.get(nid)
            _has_detail = isinstance(_nl_est, dict) and _nl_est.get("detail")
            node_h[nid] = max(BH, 20 + (len(lines) + (2 if _has_detail else 0)) * 14 + 8)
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
                label = _label_clean(node_map[nid].get("label", ""), 120)
                lines = _deorphan(_wrap(label, 11, bw - 20)[:6])
                if not lines:
                    lines = [""]
                node_lines[nid] = lines
                _nl = node_links.get(nid)
                _has_detail = isinstance(_nl, dict) and _nl.get("detail")
                node_h[nid] = max(BH, 20 + (len(lines) + (2 if _has_detail else 0)) * 14 + 8)
        for i, nid in enumerate(ns):
            positions[nid] = (start_x + i * (bw + GX), layer_y[lv], bw, lv_h)

    # Content extents recorded on the spec dict so the overview page can scale
    # and center the diagram on the page (dicts pass through _as_dict
    # unchanged, so the caller sees these keys).
    if positions:
        _cx0 = min(p[0] for p in positions.values())
        _cx1 = max(p[0] + p[2] for p in positions.values())
        spec["_used_x0"], spec["_used_w"] = _cx0, _cx1 - _cx0


    # Step 4: render nodes
    els = []
    for nid in ids:
        if nid not in positions:
            continue
        x, y, w, n_h = positions[nid]
        role = node_map[nid].get("role", "action")
        _nl = node_links.get(nid)
        href = _nl.get("href") if isinstance(_nl, dict) else _nl
        detail = _nl.get("detail", "") if isinstance(_nl, dict) else ""
        _sec_no = _nl.get("sec") if isinstance(_nl, dict) else None
        if href:
            # Clickable node: wrap the whole node in an SVG <a> targeting the
            # section anchor (#sec-NN) in the interactive web view.
            els.append(f'<a href="{href}">')
        if role == "question":
            els.append(_rect(x, y, w, n_h, rx=10, fill=P["card"], stroke=P["law"], sw=1.5))
        else:
            fill = P["party"] if role == "party" else P["out"] if role == "outcome" else P["card"]
            stroke = P["edge"]
            sw = 1.5
            kind = node_map[nid].get("kind", "")
            dash = None
            if role == "outcome" and kind:
                # Procedure trees: the border carries the legal effect at a
                # glance (the lawyer's hand-drawn prohibition distinction).
                stroke = _OUTCOME_KIND_COLORS.get(kind, stroke)
                sw = 2
                if kind == "no_obligation":
                    # Slate gray at border weight 2 reads too close to the
                    # obligations navy; the dash makes "the law imposes
                    # nothing" unmistakable from the border style alone.
                    dash = "6 4"
            els.append(_rect(x, y, w, n_h, rx=10, fill=fill, stroke=stroke, sw=sw, dash=dash))
        if auto_height and nid in node_lines:
            # Full, non-truncated label, centered vertically; the §badge pins
            # the node to its folio section, the detail line carries the
            # section's key fact — the overview summarizes, it doesn't just
            # name (P5 overview v2).
            lines = node_lines[nid]
            _d_lines = _wrap(detail, 8, w - 24)[:2] if detail else []
            if _d_lines and detail and len(_wrap(detail, 8, w - 24)) > 2:
                _d_lines[-1] = _d_lines[-1].rstrip() + " …"
            _total = len(lines) + len(_d_lines)
            start_y = y + (n_h - (len(lines) + 2) * 14) // 2 + 12
            for i, ln in enumerate(lines):
                els.append(_t(x + w // 2, start_y + i * 14, ln, 11, P["ink"], anchor="middle"))
            for di, dl in enumerate(_d_lines):
                els.append(_t(x + w // 2,
                              start_y + len(lines) * 14 + 2 + di * 11,
                              dl, 8.5, P["mute"], anchor="middle", italic=True))
            if _sec_no:
                # number badge with a DRAWN chevron — no exotic glyph (the
                # tofu lesson): "03 ›" reads as "go to section 03"
                bw_badge, bh_badge = 30, 13
                bx, by = x + 6, y + 5
                els.append(_rect(bx, by, bw_badge, bh_badge, rx=4,
                                 fill=P["law"]))
                els.append(f'<path d="M {bx + 5.5:.1f} {by + 3.5:.1f} '
                           f'l 3.2 3 l -3.2 3" fill="none" '
                           f'stroke="#FFF8F2" stroke-width="1.1"/>')
                els.append(_t(bx + 19, by + 9.5, f"{_sec_no:02d}",
                              8, "#FFF8F2", anchor="middle", bold=True))
        else:
            label = _label_clean(node_map[nid].get("label", ""), 48)
            lines = _wrap(label, 12, w - 20)[:2]
            max_chars = max(4, (w - 20) // 6)
            for i, ln in enumerate(lines):
                els.append(_t(x + w // 2, y + 20 + i * 16, _truncate(ln, max_chars), 12, P["ink"], anchor="middle"))
        if href:
            els.append("</a>")

    # Step 5: orthogonal edge routing (Manhattan: down → across → down)
    label_rects = []       # placed label boxes — no two labels may overlap
    path_segs = []         # drawn edge segments — no label may sit on a line

    def _overlap(r1, r2):
        return not (r1[2] <= r2[0] or r2[2] <= r1[0]
                    or r1[3] <= r2[1] or r2[3] <= r1[1])

    def _seg_hits_rect(p, q, r):
        """Axis-aligned segment p–q (with ~1px stroke pad) vs label rect r."""
        x0, y0, x1, y1 = r
        if p[0] == q[0]:    # vertical segment
            return (x0 - 1 <= p[0] <= x1 + 1
                    and min(p[1], q[1]) <= y1 and max(p[1], q[1]) >= y0)
        if p[1] == q[1]:    # horizontal segment
            return (y0 - 1 <= p[1] <= y1 + 1
                    and min(p[0], q[0]) <= x1 and max(p[0], q[0]) >= x0)
        return False

    # Per-fork diverging directions ("L"/"R"): a straight drop must place its
    # label on the side opposite any diverging sibling, or both of the fork's
    # labels land in the same quadrant of the vertex and cross-read.
    fork_dirs = {}
    for e_ in edges:
        a_, b_ = e_["from"], e_["to"]
        if a_ in positions and b_ in positions:
            sx_ = positions[a_][0] + positions[a_][2] // 2
            tx_ = positions[b_][0] + positions[b_][2] // 2
            if tx_ > sx_ + 10:
                fork_dirs.setdefault(a_, set()).add("R")
            elif sx_ > tx_ + 10:
                fork_dirs.setdefault(a_, set()).add("L")

    # Collinear run conflicts: two edges whose horizontal runs overlap at the
    # same gap level share one visible line (a "bus" with two drops). A label
    # centered on such a run floats over the shared segment — on the résolution
    # tree the two Nons both sat over the SAME drop and cross-read. A
    # conflicted edge labels its own final drop instead, so each word sits
    # directly above the vertical that carries it into its box.
    run_conflict = set()
    runs_by_gap = {}
    for idx_, e_ in enumerate(edges):
        a_, b_ = e_["from"], e_["to"]
        if a_ not in positions or b_ not in positions:
            continue
        sy_ = positions[a_][1] + positions[a_][3]
        ty_ = positions[b_][1]
        if ty_ <= sy_ or ty_ - sy_ > GY + 2:
            continue    # same-level or skip-level: not a shared-gap run
        lo, hi = sorted((positions[a_][0] + positions[a_][2] // 2,
                         positions[b_][0] + positions[b_][2] // 2))
        y_mid_ = sy_ + (ty_ - sy_) // 2
        runs_by_gap.setdefault(y_mid_, []).append((idx_, lo, hi))
    for lst in runs_by_gap.values():
        for i_ in range(len(lst)):
            for j_ in range(i_ + 1, len(lst)):
                ia_, loa_, hia_ = lst[i_]
                ib_, lob_, hib_ = lst[j_]
                if min(hia_, hib_) - max(loa_, lob_) > 4:
                    run_conflict.add(ia_)
                    run_conflict.add(ib_)

    # Exit stubs per gap level (source bottom-centre x): when one edge's
    # final vertical would land exactly where another edge's stub descends,
    # the two strokes abut and read as ONE continuous line source -> target —
    # a route the tree does not contain (on the résolution tree Q6's Non exit
    # abutted Q4's arrival into O3, drawing a false Q6 -> O3 path). The
    # arriving edge fans its attach point 12px into the target box instead.
    exit_x_by_gap = {}
    for idx_, e_ in enumerate(edges):
        a_, b_ = e_["from"], e_["to"]
        if a_ not in positions or b_ not in positions:
            continue
        sy_ = positions[a_][1] + positions[a_][3]
        ty_ = positions[b_][1]
        if ty_ <= sy_ or ty_ - sy_ > GY + 2:
            continue
        y_mid_ = sy_ + (ty_ - sy_) // 2
        sx_ = positions[a_][0] + positions[a_][2] // 2
        exit_x_by_gap.setdefault(y_mid_, []).append((sx_, idx_))

    for e_idx, e in enumerate(edges):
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

        # Attach-point fan: never land this edge's final vertical on another
        # edge's exit stub (see exit_x_by_gap above).
        ax = tx
        if abs(tx - sx) > 10:
            for sx2_, i2_ in exit_x_by_gap.get(y_mid, ()):
                if i2_ != e_idx and abs(sx2_ - tx) <= 2:
                    ax = tx + 12 if tx + 12 <= x2 + w2 - 8 else tx - 12
                    break

        boxes = [(nid, *positions[nid]) for nid in positions]

        def _crosses(pts_):
            """True if the polyline runs through any node box other than the
            edge's own source and target."""
            for i in range(len(pts_) - 1):
                (ax, ay), (bx_, by_) = pts_[i], pts_[i + 1]
                for nid, bx, by, bw, bh in boxes:
                    if nid in (a, b):
                        continue
                    rx0, ry0, rx1, ry1 = bx + 2, by + 2, bx + bw - 2, by + bh - 2
                    if ax == bx_:
                        if rx0 < ax < rx1 and min(ay, by_) < ry1 and max(ay, by_) > ry0:
                            return True
                    elif ry0 < ay < ry1 and min(ax, bx_) < rx1 and max(ax, bx_) > rx0:
                        return True
            return False

        # A skip-level edge (Q1 --Non--> a grandchild) routes straight down
        # THROUGH the intermediate node sitting in the same column — the line
        # cut a box in half and its label landed on the box border. When the
        # L-path crosses any box, detour: drop 8px into the inter-layer gap
        # (always box-free), cross to the target's column there, then straight
        # down into the target. If that column is blocked too, hop via a lane
        # just past the blocker and re-enter the target from above.
        pts = [(sx, sy), (sx, y_mid), (ax, y_mid), (ax, ty)]
        if _crosses(pts):
            g1 = sy + 8 if ty - (sy + 8) >= 16 else sy + max(4, (ty - sy) // 4)
            cand = [(sx, sy), (sx, g1), (ax, g1), (ax, ty)]
            if not _crosses(cand):
                pts, y_mid = cand, g1
            else:
                blockers = [bx + bw for nid, bx, by, bw, bh in boxes
                            if nid not in (a, b) and bx + 2 < tx < bx + bw - 2
                            and min(g1, ty) < by + bh - 2 and max(g1, ty) > by + 2]
                lane = (max(blockers) + 12) if blockers else tx + w2 // 2 + 12
                pts = [(sx, sy), (sx, g1), (lane, g1), (lane, ty - 8),
                       (tx, ty - 8), (tx, ty)]
                y_mid = ty - 8
        d_attr = f"M {pts[0][0]} {pts[0][1]} " + " ".join(
            f"L {x} {y}" for x, y in pts[1:])
        els.append(
            f'<path d="{d_attr}" '
            f'fill="none" stroke="{P["arrow"]}" stroke-width="1.5" marker-end="url(#arr)"/>'
        )
        for i in range(len(pts) - 1):
            path_segs.append((pts[i], pts[i + 1]))
        lab = _label_clean(e.get("label", ""), 24)
        if len(lab) < 2:
            continue
        # Every branch carries its own label, sitting ON that branch's own
        # exclusive segment — the flowchart reading rule "the word sits on the
        # line it names". Two earlier conventions both failed the glance
        # test: labels at the arrowhead made a row of forks read as one line
        # ("Oui Non Non Oui"), and labels 6px either side of the fork vertex
        # clustered into an unreadable stack. So:
        #   diverging branch -> centered on its own horizontal run (above the
        #                      line; for box-avoidance detours, below it — the
        #                      run hugs the source box, nothing fits between)
        #   straight drop    -> beside its own vertical, on the side opposite
        #                      any diverging sibling, centered on the long drop
        #   shared-bus run   -> at its own final drop (two edges whose runs
        #                      overlap draw one shared line; a mid-run label
        #                      would float over the OTHER edge's drop)
        # A label can only be cross-read when it floats near the shared fork
        # vertex; mid-run and mid-drop positions belong to exactly one branch.
        detoured = len(pts) > 4
        diverging = abs(tx - sx) > 10
        lw = 5.5 * len(lab) + 8
        if diverging:
            if e_idx in run_conflict and not detoured:
                # shared-bus case: label beside this edge's own final drop,
                # below the bus line — the word hugs the vertical that carries
                # it into its box and never floats over anyone's run. When
                # the attach was fanned, anchor on the side away from the
                # neighbouring stub.
                collinear = [(sx2_, i2_) for sx2_, i2_ in exit_x_by_gap.get(y_mid, ())
                             if i2_ != e_idx and abs(sx2_ - ax) <= 14]
                if collinear:
                    # fan case: anchor away from the stub
                    lx, anchor = (ax + 6, "start") if collinear[0][0] < ax else (ax - 6, "end")
                elif ax > sx:
                    lx, anchor = ax - 6, "end"     # run arrives from the left
                else:
                    lx, anchor = ax + 6, "start"   # run arrives from the right
                ly = (y_mid + ty) // 2 + 4
                x0 = lx - lw if anchor == "end" else lx
                base = (x0, ly - 9, x0 + lw, ly + 3)
            else:
                lx, anchor = (sx + tx) // 2, "middle"
                if detoured:
                    ly = y_mid + 15
                    base = (lx - lw / 2, y_mid + 6, lx + lw / 2, y_mid + 18)
                else:
                    ly = y_mid - 7
                    base = (lx - lw / 2, y_mid - 19, lx + lw / 2, y_mid - 5)
        else:
            if "R" in fork_dirs.get(a, ()):      # sibling runs right
                lx, anchor = sx - 6, "end"       # -> label left of the drop
            else:                                # open right (or no sibling)
                lx, anchor = sx + 6, "start"
            if ty - sy > GY + 2:
                # skip-level straight drop (target two+ layers down the same
                # column): the drop's midpoint sits beside the INTERMEDIATE
                # boxes — label the first gap below the fork instead, which
                # is box-free by construction
                ly = sy + 16
            else:
                # a detoured straight drop has its long segment below the gap
                # hop: center the label on that segment, not the 8px stub
                vy0 = y_mid if (ty - y_mid) > (y_mid - sy) else sy
                ly = (vy0 + ty) // 2 + 4
            x0 = lx - lw if anchor == "end" else lx
            base = (x0, ly - 9, x0 + lw, ly + 3)
        # Collision-free placement: stagger until the label clears every
        # drawn label, every node box, and every edge line. A label touching
        # any of these is how "the Non pointed at the wrong box" happens —
        # make that geometrically impossible.
        placed = None
        for dy in (0, 18, -18, 36, -36, 54, -54, 72, -72):
            r = (base[0], base[1] + dy, base[2], base[3] + dy)
            if any(_overlap(r, lr[:4]) for lr in label_rects):
                continue
            if any(_overlap(r, (p[0] + 2, p[1] + 2, p[0] + p[2] - 2, p[1] + p[3] - 2))
                   for p in positions.values()):
                continue
            if any(_seg_hits_rect(s1, s2, r) for s1, s2 in path_segs):
                continue
            placed = (r, dy)
            break
        if placed is None:
            # Every stagger slot is taken: keep the label at its branch's own
            # position rather than drop it — an unlabeled branch is a worse
            # failure than a tight label, and the exclusive-segment rule
            # already keeps same-fork labels apart.
            placed = (base, 0)
        r, dy = placed
        label_rects.append((r[0], r[1], r[2], r[3], lab))
        els.append(_t(lx, ly + dy, lab, 10, P["body"], bold=True, anchor=anchor))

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
    # Chronological order (P4a vision round: a folio showed "J+3 ans" AFTER
    # "J+6 ans" — the client's temporal reading was broken). Relative J+N
    # labels sort by their day offset; real dates by (y, m, d); anything
    # unparseable stays in emission order at the end (stable sort).
    _FR_MONTHS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3,
                  "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "août": 8,
                  "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
                  "décembre": 12, "decembre": 12}

    # Compound offsets: a deadline is rarely the round date — "J+9 ans − 6
    # mois" (congé donné 6 mois AVANT l'échéance) must sort BEFORE "J+9 ans".
    # An offset label is a sum of signed terms; unsigned terms count as "+".
    _J_UNIT = r"(?:jours?|semaines?|mois|ans?|ann[ée]es?|heures?)"
    _J_TERM = rf"[+\-\u2212]?\s*\d+\s*{_J_UNIT}?"
    _J_FULL = re.compile(rf"^[Jj]\s*(?:{_J_TERM}\s*)+$")
    _J_FIND = re.compile(
        rf"([+\-\u2212])?\s*(\d+)\s*({_J_UNIT})")

    def _tkey(item):
        idx, m = item  # enumerate yields (index, milestone)
        d = str(m.get("date", "")).strip()
        if _J_FULL.match(d):
            days = 0
            for sign, n, u in _J_FIND.findall(d):
                n = int(n)
                u = (u or "j").lower()
                mult = (7 if u.startswith("s") else 30 if u.startswith("mo")
                        else 365 if u.startswith("a")
                        else 0 if u.startswith("h") else 1)
                days += (-n if sign in ("-", "\u2212") else n) * mult
            return (0, days, idx)
        dm = re.match(r"^(\d{1,2})\s*(?:er)?\s+([a-zéûè]+)\s+(\d{4})$", d.lower())
        if dm and dm.group(2) in _FR_MONTHS:
            return (1, (int(dm.group(3)), _FR_MONTHS[dm.group(2)], int(dm.group(1))), idx)
        ym = re.match(r"^(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?$", d)
        if ym:
            return (1, (int(ym.group(1)), int(ym.group(2)), int(ym.group(3) or 1)), idx)
        if re.match(r"^\d{4}$", d):
            return (1, (int(d), 12, 31), idx)
        return (2, 0, idx)

    ms = [m for _, m in sorted(enumerate(ms), key=_tkey)]
    x0, x1, n = MG + 60, MG + CW - 60, len(ms)
    step = (x1 - x0) / (n - 1) if n > 1 else 0
    lab_w = max(60, min(130, step - 12))
    # Stagger when crowded: forced on for 9+ milestones, conditional otherwise.
    stagger = 12 if (n > 8 or lab_w > step - 12) else 0
    els = [_line(x0, 40, x1, 40, stroke=P["arrow"], sw=2)]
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
        els.append(f'<circle cx="{x}" cy="40" r="6" fill="{col}" stroke="{stroke_col}" stroke-width="1.5"/>')
        # Keep the extreme milestones' centered labels INSIDE the page —
        # centered at x their half-width can spill past the right margin
        # (iteration_04 vision QA, fc_02: last jalon label off-margin).
        tx = min(max(x, MG + lab_w / 2 + 8), MG + CW - lab_w / 2 - 8)
        els.append(_t(tx, 62, m.get("date", ""), 10, P["body"], anchor="middle", bold=True))
        yoff = stagger if i % 2 else 0
        # Truncated multi-line labels end with an ellipsis so no word appears
        # silently cut (e.g. "Fin confidenti").
        lines = _wrap(m.get("label", ""), 8, lab_w)[:2]
        if len(_wrap(m.get("label", ""), 8, lab_w)) > 2 and lines:
            lines[-1] += " …"
        for j, ln in enumerate(lines):
            els.append(_t(tx, 77 + yoff + j * 11, ln, 8, P["mute"], anchor="middle"))
    return 100 + stagger, "".join(els)

def _dg_risk(spec):
    risks = spec.get("risks", [])[:CAPS["visual_items"]]
    buckets = {"low": [], "medium": [], "high": []}
    for r in risks:
        buckets.setdefault(r.get("level", "medium"), []).append(r)
    # Only draw columns that have risks. An empty "Faible" column wastes a
    # third of the width and tells the client nothing.
    cols = [(k, lab, col) for k, lab, col in [("low", "Faible", P["ok"]),
                                              ("medium", "Mod\u00e9r\u00e9", P["warn"]),
                                              ("high", "\u00c9lev\u00e9", P["bad"])]
            if buckets.get(k)]
    if not cols:
        return 0, ""
    n = len(cols)
    cw = (CW - 20 * (n - 1)) / n
    els, bottom = [], 44
    for i, (k, lab, col) in enumerate(cols):
        x = MG + i * (cw + 20)
        bucket = buckets[k]
        els.append(_rect(x, 0, cw, 26, rx=6, fill=col))
        els.append(_t(x + cw // 2, 17, f"{lab} ({len(bucket)})", 12, "#FFF8F2",
                      anchor="middle", bold=True))
        yy = 40
        for r in bucket:
            els.append(f'<circle cx="{x + 5}" cy="{yy - 3}" r="3" fill="{col}"/>')
            for j, ln in enumerate(_wrap(r.get("concept", ""), 10, cw - 14)[:2]):
                els.append(_t(x + 12, yy + j * 13, ln, 10, P["body"]))
            yy += len(_wrap(r.get("concept", ""), 10, cw - 14)[:2]) * 13 + 2
            desc = r.get("description") or ""
            if desc:
                dl = _wrap(desc, 9, cw - 14)[:2]
                for j, ln in enumerate(dl):
                    els.append(_t(x + 12, yy + j * 12, ln, 9, P["mute"]))
                yy += len(dl) * 12
            # Show the deadline only when it adds information the description
            # does not already carry (the model tends to repeat it in both).
            dl_val = (r.get("deadline") or "").strip()
            if dl_val and dl_val not in desc:
                # tight under its own item: the inter-item gap (below) does
                # the separation — a floating deadline line midway between
                # two items can be read as the WRONG clause's délai
                # (iteration_04 vision QA).
                els.append(_t(x + 12, yy + 4, dl_val, 9, P["mute"], italic=True))
                yy += 10
            yy += 12
        bottom = max(bottom, yy)
    return bottom + 8, "".join(els)

def _dg_table(spec):
    hd = spec.get("headers", [])
    raw_rows = spec.get("rows", [])
    # Collapse runs of identical rows (iteration_04: a cash-flow table of 10
    # rows "Mois N · 2 000 € · 350 €" — repetition carries no information and
    # reads as filler). The first occurrence keeps its label; the run becomes
    # a single "…" row stating the repeat count, honestly.
    rows = []
    i = 0
    while i < len(raw_rows):
        row = raw_rows[i]
        body = [str(c) for c in row[1:]]
        j = i + 1
        while j < len(raw_rows) and [str(c) for c in raw_rows[j][1:]] == body:
            j += 1
        if j - i >= 3:
            rows.append(row)
            marker = [str(row[0]), *["" for _ in body]]
            marker[0] = f"… ({j - i - 1} lignes identiques)"
            rows.append(marker)
        else:
            rows.extend(raw_rows[i:j])
        i = j
    rows = rows[:10]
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

def _dg_obligation_matrix(spec):
    """Obligation Matrix (ISO 24495 / CLM): rows = obligations, columns =
    Obligor, Obligee, Duty, Due, Status. Status is color-encoded: green=done,
    amber=pending, red=overdue (paper §Obligation Matrix + §Visual Encoding)."""
    rows = (spec.get("obligations") or [])[:CAPS["visual_items"]]
    if not rows or not isinstance(rows, list):
        return 0, ""
    cols = [
        ("obligor", "Débiteur", "Obligor"),
        ("obligee", "Créancier", "Obligee"),
        ("duty", "Obligation", "Duty"),
        ("deadline", "Échéance", "Due"),
        ("status", "État", "Status"),
    ]
    # Column widths: duty is dominant, status is narrow. The remaining width
    # is split between the TWO "other" columns (obligor + obligee), so each
    # gets half — otherwise the row overflows the content width (CW).
    duty_w, due_w, status_w = 300, 110, 90
    fixed = due_w + status_w
    other = max(1, (CW - duty_w - fixed) // 2)
    cw = [other, other, duty_w, due_w, status_w]
    hd = [c[1] for c in cols]  # FR labels; diagrams carry FR chrome (cf. _dg_risk)
    els = [_rect(MG, 0, CW, 24, fill=P["dark"])]
    x = MG
    for i, h in enumerate(hd):
        els.append(_t(x + 8, 16, _label_clean(h), 10, "#F0EEE2", bold=True))
        x += cw[i]
    status_col = {
        "done": P["ok"], "complete": P["ok"], "pending": P["warn"],
        "active": P["warn"], "overdue": P["bad"],
    }
    yy = 24
    for ri, row in enumerate(rows):
        vals = [
            row.get("obligor", ""), row.get("obligee", ""),
            row.get("duty", ""), row.get("deadline", ""),
            row.get("status", ""),
        ]
        # Duty wraps to up to 2 lines; others single line.
        duty_lines = _wrap(str(vals[2]), 10, cw[2] - 14)
        if len(duty_lines) > 2:
            duty_lines = duty_lines[:2]
            duty_lines[-1] += " \u2026"
        row_h = 14 + (max(len(duty_lines), 1) - 1) * 12
        els.append(_rect(MG, yy, CW, row_h, fill=P["card"] if ri % 2 == 0 else P["alt"]))
        x = MG
        for i in range(5):
            if i == 2:
                for j, ln in enumerate(duty_lines):
                    els.append(_t(x + 8, yy + 14 + j * 12, ln, 10, P["body"]))
            elif i == 4:
                st = str(vals[4]).strip().lower()
                col = status_col.get(st, P["mute"])
                label = (vals[4] or "—").upper()[:12]
                els.append(f'<circle cx="{x + 10}" cy="{yy + 10}" r="4" fill="{col}"/>')
                els.append(_t(x + 22, yy + 14, label, 9, col, bold=True))
            else:
                els.append(_t(x + 8, yy + 14, _label_clean(vals[i]), 10, P["body"]))
            x += cw[i]
        yy += row_h
    return yy + 6, "".join(els)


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
            els.append(_rect(x, 20, bw, BH, rx=8, fill=P["card"], stroke=rc, sw=2))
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
            els.append(_rect(x, 0, bw, BH, rx=8, fill=P["party"], stroke=rc, sw=2))
            els.append(_t(x + bw // 2, 28, r.get("name", ""), 13, P["ink"], anchor="middle", bold=True))
    n = len(children)
    if n:
        gap = max(24, min(220, (CW - n * BW) / (n + 1)))
        for i, c in enumerate(children):
            x = MG + gap + i * (BW + gap)
            rc = role_col(c.get("role"))
            els.append(_rect(x, 80, BW, BH, rx=8, fill=P["card"], stroke=rc, sw=2))
            els.append(_t(x + BW // 2, 100, c.get("name", ""), 12, P["ink"], anchor="middle", bold=True))
            els.append(_t(x + BW // 2, 116, c.get("role", ""), 10, rc, anchor="middle"))
            els.append(f'<line x1="{MG + CW // 2}" y1="{BH}" x2="{x + BW // 2}" y2="80" stroke="{P["arrow"]}" stroke-width="1.2" marker-end="url(#arr)"/>')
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
        els.append(_rect(MG, yy, 18, 18, rx=3, fill=box_fill, stroke=box_stroke, sw=1.5))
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
    els.append(_line(MG, base_y, MG + CW, base_y, stroke=P["rule"], sw=1.5))
    return chart_h + 70, "".join(els)

# ── Diagram-design types (ported from the diagram-design taxonomy) ────────
# tree, layers, pyramid, quadrant, state, process, swimlane, gantt, nested.
# Each follows the diagram-design rules: shape carries type, one navy accent
# reserved for focal elements, hairline borders (default sw=1.5), 4px-grid
# coordinates.

def _dg_tree(spec):
    """Tree: parent → children hierarchy. spec: {nodes:[{id,label,parent}]}."""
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
                els.append(_line(x + BW // 2, y + BH, kx + BW // 2, y + BH + GY, stroke=P["arrow"]))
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
        els.append(_line(x1, y + BH, x1, ym, stroke=P["arrow"]))
        els.append(_line(x1, ym, x2, ym, stroke=P["arrow"]))
        els.append(_line(x2, ym, x2, y + BH, stroke=P["arrow"]))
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
            els.append(_line(x + BW, y + BH // 2, x + BW + GX, y + BH // 2, stroke=P["arrow"]))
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
                els.append(_line(sx + w, y + lane_h // 2, sx + w + 16, y + lane_h // 2, stroke=P["arrow"]))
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
    "waterfall": _dg_waterfall, "obligation_matrix": _dg_obligation_matrix,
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
             or spec.get("bars") or spec.get("obligations")
             or spec.get("layers") or spec.get("levels") or spec.get("quadrants")
             or spec.get("states") or spec.get("steps") or spec.get("lanes")
             or spec.get("tasks") or spec.get("groups"))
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


# A body cell that is a form placeholder rather than a value. On a blank
# (unfilled) template, a table full of "X €" / "[montant]" cells is noise the
# client cannot use (iteration_04 vision QA, lgf_cns_01 p4).
_PLACEHOLDER_CELL = re.compile(
    # X / Y / [montant] / ______ / … / ? / N/A — a bare NUMBER is a real
    # value, never a placeholder (the cell "100 €" is information).
    r"^\s*(?:[XYZ]|\[[^\]]{0,40}\]|_{3,}|[.?…]{1,4}|N/?A)\s*"
    r"(?:€|%|EUR|ans?|mois|jours?)?\s*$", re.IGNORECASE)


def _spec_numbers(node, acc=None):
    """Collect amount-like numbers (≥ 100) from a visual spec — the same
    class check_numbers flags — so a visual can be matched against the
    pipeline's number warnings."""
    if acc is None:
        acc = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("anchor", "priority"):   # structural keys
                continue
            _spec_numbers(v, acc)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _spec_numbers(v, acc)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        if abs(node) >= 100:
            acc.append(int(abs(node)))
    elif isinstance(node, str):
        for m in re.findall(r"\d[\d\s]{2,}", node):
            n = int(re.sub(r"\D", "", m) or 0)
            if n >= 100:
                acc.append(n)
    return acc


# values the number guard flagged AND the owning visual — paired up in
# render_folio so a guard-caught visual is OMITTED, never printed
def _warning_matched_visuals(visuals, number_warnings):
    """Return {index_in_visuals: set(matched warning values)} for visuals
    whose spec carries figures the guard flagged as absent from the source
    (review_cession_01: a waterfall of 1 000 000 € on a ZERO-amount blank
    template — printing it would be the worst thing shown to the client)."""
    wanted = set()
    for w in number_warnings or []:
        try:
            wanted.add(int(re.sub(r"\D", "", str(w.get("value", ""))) or 0))
        except (ValueError, TypeError):
            continue
    if not wanted:
        return {}
    matched = {}
    for i, v in enumerate(visuals or []):
        nums = set(_spec_numbers(_as_dict(v).get("spec")))
        hit = nums & wanted
        if hit:
            matched[i] = hit
    return matched


def _placeholder_only_table(v):
    """True when a value column of a table visual is ≥ 60% placeholders —
    the table then pretends a precision the (blank) source does not have,
    even if its label columns are informative (iteration_04, lgf_cns_01:
    « Montant » = X € / Y € / 1 mois, while « Modalités » was real text)."""
    if _as_dict(v).get("type") != "table":
        return False
    rows = (_as_dict(v).get("spec") or {}).get("rows") or []
    body_cols = max((len(r) for r in rows), default=0) - 1
    if body_cols < 1 or len(rows) < 3:
        return False
    for ci in range(1, body_cols + 1):
        cells = [str(r[ci]) for r in rows if len(r) > ci]
        if cells and sum(1 for c in cells
                         if _PLACEHOLDER_CELL.match(c)) / len(cells) >= 0.6:
            return True
    return False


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
        if _placeholder_only_table(v):
            dropped.append(v)   # placeholder-only table: omit, don't print
            continue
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
# Fixed inter-block gap (P5 "mise en page naturelle"): blocks follow one
# another like typeset paragraphs — sized by their content, never spread to
# fill the page. The user's verdict on the stretched-gap composition was
# final: "que les paragraphes soient les uns après les autres, selon leur
# nombre et leur taille, sans override". Leftover space stays at the bottom,
# where a typesetter would leave it.
BLOCK_GAP = 28


def _layout_blocks(blocks):
    """Position (height, els-at-y0) blocks in the usable zone: natural flow —
    top-aligned, fixed BLOCK_GAP between blocks, no stretch distribution."""
    if not blocks:
        return []
    y = USABLE_Y_TOP
    els = []
    for h, sub in blocks:
        els.append(f'<g transform="translate(0,{y:.0f})">{sub}</g>')
        y += h + BLOCK_GAP
    return els


def _draw_reference_articles(articles, lang="fr", header=True, expanded=False):
    """Strip of the corpus articles actually retrieved during the analysis.
    Rendered at y=0; the caller positions it via <g transform>. Existence and
    retrieval hold by construction here (these articles come from the corpus
    itself), which is the honest version of the claim. Deduped, max 6."""
    seen, arts = set(), []
    for a in articles or []:
        a = _as_dict(a)
        key = (str(a.get("code", "")).strip(), str(a.get("article", "")).strip())
        if not all(key) or key in seen:
            continue
        seen.add(key)
        arts.append(a)
    arts = arts[:8 if expanded else 6]
    if not arts:
        return 0, ""
    els = []
    yy = 0
    if header:
        els.append(_t(MG, 4, _l10n(lang, "ref_basis"), 10, P["mute"], SANS, bold=True))
        yy = 26
    from grounding import display_article
    for a in arts:
        # display form: re-insert the dashes the corpus keys dropped
        # (vision QA read "art. L14547" as malformed — clients read law
        # numbers WITH their dashes)
        ref = f"{a.get('code')} · art. {display_article(a.get('code', ''), str(a.get('article', '')))}"
        snippet = _sentence_excerpt(re.sub(r"\s+", " ", str(a.get("text", ""))).strip(),
                                    150 if expanded else 110)
        els.append(f'<circle cx="{MG + 4}" cy="{yy + 12 - 3}" r="2.6" fill="{P["law"]}"/>')
        if expanded:
            # bibliography rows on a dedicated page: reference on its own
            # line, excerpt below — the page reads as a composed apparatus.
            els.append(_t(MG + 14, yy + 12, ref, 11, P["law"], bold=True))
            if snippet:
                els.append(_t(MG + 14, yy + 28, snippet, 10, P["body"]))
            yy += 44
        else:
            els.append(_t(MG + 14, yy + 12, f"{ref} · {snippet}" if snippet else ref, 11, P["body"]))
            yy += 22
    return yy + 6, "".join(els)


def _build_review_pages(result, total_pages, footnote_text=None, lang="fr", footnote_state=None):
    """Build the REVUE section pages. Blocks are rendered at y=0 and
    positioned at layout time, so leftover space is distributed when a page
    is underfilled.
    Returns (pages, dropped_section_titles, ref_placed)."""
    title = result.get("title", "Document juridique")
    # Subtitle is template chrome: always localised to the detected language,
    # never taken from the LLM (which may emit it in the wrong language).
    subtitle = _l10n(lang, "subtitle")
    sections = result.get("sections", [])[:CAPS["max_sections"]]
    chips = result.get("risk_chips", [])
    dropped_section_titles: List[str] = []

    def chrome(page_n):
        ft = footnote_text if page_n == total_pages else None
        fs = footnote_state if page_n == total_pages else None
        return _page_chrome(title, subtitle, plate_label=_l10n(lang, "plate_review", n=page_n),
                            page=page_n, total=total_pages, footnote_text=ft, lang=lang,
                            footnote_state=fs)

    pages, cur_blocks, cur_h = [], [], 0
    page_n = 1
    stopped = False  # True once the review-page cap forced a break
    ref_placed = False

    def flush():
        pages.append(_assemble(chrome(page_n) + _layout_blocks(cur_blocks)))

    # Summary block
    summary = result.get("summary", "")
    if summary:
        full_lines = _wrap(summary, 13, CW - 40)
        max_lines = max(2, int((USABLE - 140) / 18))
        lines = full_lines[:max_lines]
        if len(full_lines) > max_lines and lines:
            lines[-1] += "…"
        h = 46 + 18 * len(lines)
        sub = [_rect(MG, 0, CW, h, rx=12, fill=P["card"], stroke=P["edge"]),
               _t(MG + 20, 24, _l10n(lang, "summary"), 12, P["law"], bold=True)]
        for i, ln in enumerate(lines):
            # justified: the boxed paragraph sets like a typeset acte (the
            # ragged right edge inside a full-width box read as a defect)
            _draw_justified(sub, MG + 20, 44 + 18 * i, ln, 13, CW - 40,
                            P["body"], justify=(i < len(lines) - 1))
        cur_blocks.append((h + 26, "".join(sub)))
        cur_h += h + 26

    # Risk chips: page 1 only, dropped if they do not fit after the summary
    if chips:
        ch, chip_els = _draw_risk_chips(chips, 0, lang=lang)
        if cur_h + ch < USABLE - 60:
            cur_blocks.append((ch + 34, "".join(chip_els)))
            cur_h += ch + 34

    # Sections, packed to fit
    for n, sec in enumerate(sections, 1):
        h, sec_els = _draw_section(n, sec, 0, lang=lang)
        if cur_h + h > USABLE - 30:
            flush()
            if page_n >= CAPS["review_pages"]:
                for dn, dsec in enumerate(sections[n - 1:], start=n):
                    dropped_section_titles.append(dsec.get("title", f"Section {dn}"))
                cur_blocks, cur_h = [], 0
                stopped = True
                break
            page_n += 1
            cur_blocks, cur_h = [], 0
        cur_blocks.append((h, "".join(sec_els)))
        cur_h += h

    # Legal basis strip: last block of the last review page; skipped once the
    # review budget is exhausted (never starts a new page on its own)
    rh, ref_els = _draw_reference_articles(result.get("retrieved_articles"), lang=lang)
    if not stopped and rh and cur_h + rh <= USABLE - 30 and page_n <= CAPS["review_pages"]:
        cur_blocks.append((rh, ref_els))
        cur_h += rh
        ref_placed = True

    if cur_blocks or not pages:
        flush()

    return pages, dropped_section_titles, ref_placed


def _build_overview_page(overview_spec, page, total, footnote_text=None, node_links=None, lang="fr", ref_block=None, footnote_state=None):
    """Render overview using the native flowchart spec, scaled and centered on
    the content extents recorded by _dg_flowchart. When ref_block (a
    pre-rendered legal-basis strip) is given and there is room below the
    diagram, host it at the bottom of the page.
    Returns (page_svg, ref_placed)."""
    els = _page_chrome(_l10n(lang, "overview_title"),
                       _l10n(lang, "overview_subtitle"),
                       plate_label=_l10n(lang, "plate_overview"), page=page, total=total,
                       footnote_text=footnote_text, lang=lang,
                       footnote_state=footnote_state)
    diagram_bottom = 0.0
    if overview_spec and overview_spec.get("nodes"):
        ov_spec = _as_dict(overview_spec)
        ov_spec["_auto_height"] = True  # full labels, no mid-word truncation
        h, rendered = _dg_flowchart(ov_spec, node_links=node_links)
        if h:
            avail_h = USABLE - 40
            used_w = max(1.0, float(ov_spec.get("_used_w") or CW))
            x0 = float(ov_spec.get("_used_x0") or MG)
            if h > avail_h:
                scale = avail_h / h
            else:
                # Grow small diagrams (capped) so the page never reads empty
                scale = min(avail_h / h, CW / used_w, 1.6)
            tx = MG + (CW - used_w * scale) / 2 - x0 * scale
            ty = USABLE_Y_TOP + max(0.0, (avail_h - h * scale) / 2)
            els.append(
                f'<g transform="translate({tx:.1f},{ty:.1f}) scale({scale:.3f})">{rendered}</g>'
            )
            diagram_bottom = ty + h * scale
            # Overview legend (P5 v2): the badges only help if the reader
            # sees one — the caption is LED BY the badge itself, drawn with
            # an "X" placeholder: the legend IS the key (user request).
            if node_links and any(isinstance(v, dict) and v.get("sec")
                                  for v in node_links.values()):
                _ly = diagram_bottom + 26
                _bw, _bh = 30, 13
                els.append(_rect(MG, _ly - 9.5, _bw, _bh, rx=4, fill=P["law"]))
                els.append(f'<path d="M {MG + 5.5:.1f} {_ly - 6:.1f} '
                           f'l 3.2 3 l -3.2 3" fill="none" '
                           f'stroke="#FFF8F2" stroke-width="1.1"/>')
                els.append(_t(MG + 19, _ly, "X", 8, "#FFF8F2",
                              anchor="middle", bold=True))
                els.append(_t(MG + _bw + 10, _ly,
                              _l10n(lang, "overview_legend"), 10, P["mute"],
                              italic=True))
                diagram_bottom += 22
        else:
            els.append(_t(MG, 400, _l10n(lang, "spec_vide"), 13, P["mute"], italic=True))
    else:
        els.append(_t(MG, 400, _l10n(lang, "dia_app"),
                      13, P["mute"], italic=True))
    placed = False
    if ref_block:
        rh_b, ref_els_b = ref_block
        strip_top = USABLE_Y_BOT - rh_b - (34 if footnote_text else 10)
        if strip_top - diagram_bottom >= 24:
            els.append(f'<g transform="translate(0,{strip_top:.0f})">{ref_els_b}</g>')
            placed = True
    return _assemble(els), placed


def _build_visuals_page(packed, page, total, footnote_text=None, lang="fr", ref_block=None, footnote_state=None):
    els = _page_chrome(_l10n(lang, "visuals_title"), _l10n(lang, "visuals_subtitle"),
                       plate_label=_l10n(lang, "plate_visuals", n=page), page=page, total=total,
                       footnote_text=footnote_text, lang=lang,
                       footnote_state=footnote_state)
    blocks = []
    for v, h, rendered in packed:
        label = v.get("type", "diagramme").replace("_", " ").upper()
        sub = [_t(MG, 0, _l10n(lang, "diagram", label=label), 12, P["law"], bold=True)]
        y0 = 24
        if v.get("why"):
            why_lines = _wrap(v["why"], 11, CW - 8)
            why_line = why_lines[0] + (" …" if len(why_lines) > 1 else "")
            sub.append(_t(MG + 4, y0, why_line, 11, P["mute"], italic=True))
            y0 += 20
        sub.append(f'<g transform="translate(0,{y0})">{rendered}</g>')
        # Block height = label + optional why line + diagram + base gap;
        # _layout_blocks adds more gap when the page is underfilled.
        blocks.append((y0 + h + 40, "".join(sub)))
    # Fallback host for the legal-basis strip when neither review nor
    # overview pages could take it: appended as the final block.
    if ref_block:
        rh_b, ref_els_b = ref_block
        if rh_b and sum(bh for bh, _ in blocks) + rh_b <= USABLE:
            blocks.append((rh_b, ref_els_b))
    els.extend(_layout_blocks(blocks))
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
            sec = _as_dict(sections[best])
            # Depth, not just navigation (P5 overview v2): each box carries
            # the section's most fact-bearing line — a figure-bearing claim
            # first (montant/duree), else the first key point — so the
            # overview reads as a summary map, not eight empty boxes.
            detail = ""
            claims = [c for c in (sec.get("claims") or []) if isinstance(c, dict)]
            # the most TELEGRAPHIC fact wins: a detail line is a caption, not
            # a sentence — the shortest figure-bearing claim, else the
            # shortest key point (a long first claim truncated mid-thought
            # read worse than no detail at all)
            facts = [str(c.get("text", "")).strip() for c in claims
                     if c.get("kind") in ("montant", "duree", "condition")
                     and c.get("text")]
            facts += [str(kp).strip() for kp in (sec.get("key_points") or [])
                      if kp and str(kp).strip()]
            if facts:
                detail = min(facts, key=len)[:64]
            if not detail:
                detail = _truncate(re.sub(r"\s+", " ",
                                          str(sec.get("text", ""))), 52)
            links[nid] = {"href": f"#sec-{best + 1:02d}", "sec": best + 1,
                          "detail": detail}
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


def render_folio(result):
    """Single-pass folio builder. Returns (pages, dropped_visuals, mermaid_failed).
    Hard cap: total pages never exceeds CAPS['max_total_pages']."""
    result = _as_dict(result)
    mode = result.get("mode", "contract")
    lang = _detect_result_lang(result)
    if result.get("grounded") is False:
        # Coverage gate fired: the pipeline refused to generate without
        # retrieval. The refusal IS the deliverable.
        return [_refusal_page(result, lang)], [], False
    if mode == "concept":
        return [_concept_page(result, lang)], [], False
    if mode == "procedure":
        return [_procedure_page(result, lang)], [], False

    overview_spec = _as_dict(result.get("overview_flowchart"))
    # Deduplicate: drop any visual that's a near-duplicate of the overview
    visuals = [v for v in result.get("visuals", []) if not _dup_of_overview(v, overview_spec)]
    has_overview = bool(overview_spec and overview_spec.get("nodes"))

    # Guard-linked visual omission (P5): a visual carrying figures the
    # number-guard flagged as ABSENT FROM THE SOURCE must not print — ever.
    # With compact annexes it would otherwise come back (it was previously
    # hidden by the page budget alone). The matched warnings are also
    # subtracted from the footnote count: an omitted visual's figures are no
    # longer shipped content.
    _warn_matched = _warning_matched_visuals(visuals, result.get("number_warnings"))
    _guard_dropped = []
    if _warn_matched:
        _guard_dropped = [v for i, v in enumerate(visuals) if i in _warn_matched]
        visuals = [v for i, v in enumerate(visuals) if i not in _warn_matched]

    # Budget: review(3) + overview(0|1) + visuals(<=1) <= max_total_pages(5).
    # Content outranks decoration — see CAPS.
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
    # P0/P1 verdict chip (contract mode): the firewall verdict + claim
    # grounding score + flagged figures, on the deliverable itself.
    fw = result.get("firewall_valid")
    grounding = result.get("grounding") or {}
    n_warnings = len(result.get("number_warnings") or [])
    footnote_state = None
    # P2c: an out-of-corpus regime qualifies the ENTIRE document and
    # forces the warning state; the message itself is inserted just before
    # composition so it LEADS the footnote.
    regime_gap = result.get("regime_gap")
    if regime_gap:
        footnote_state = "warn"
    if fw is True:
        footnote_state = "ok"
        part = _l10n(lang, "cites_verified")
        if grounding.get("claims_total"):
            part += f" · {grounding.get('claims_supported', 0)}/{grounding['claims_total']} " + (
                "affirmations sourcées" if lang == "fr" else "claims sourced")
        footnote_parts.insert(0, part)
    elif fw is False:
        footnote_state = "warn"
        part = _l10n(lang, "cites_failed")
        if grounding.get("claims_total"):
            part += f" · {grounding.get('claims_supported', 0)}/{grounding['claims_total']} " + (
                "affirmations sourcées" if lang == "fr" else "claims sourced")
        footnote_parts.insert(0, part)
    # figures flagged on SHIPPED content only: warnings whose figures
    # belonged to a guard-omitted visual no longer qualify the folio
    _dropped_vals = {str(v) for hits in _warn_matched.values() for v in hits}
    n_warnings = len([w for w in (result.get("number_warnings") or [])
                      if str(w.get("value", "")) not in _dropped_vals]) \
        if _warn_matched else len(result.get("number_warnings") or [])
    if n_warnings:
        footnote_parts.append(_l10n(lang, "numbers_flagged", n=n_warnings))
    # Template-state honesty (2026-08-30): leads the footnote — an unfilled
    # template qualifies the ENTIRE deliverable, so it outranks the verdict.
    if (tpl_n := result.get("template_placeholders")):
        footnote_parts.insert(0, _l10n(lang, "template_warning", n=tpl_n))
        footnote_state = "warn"
    _all_dropped_visuals = list(dropped_visuals) + list(_guard_dropped)
    if _all_dropped_visuals:
        footnote_parts.append(
            _l10n(lang, "visuels_omis", items=", ".join(_as_dict(v).get("type", "?") for v in _all_dropped_visuals[:5]))
        )

    # We pre-build with estimate; actual page count may be less if review is short.
    # Compute total_pages conservatively (cap at estimate).
    total_pages = total_pages_estimate

    # 1. Build review pages FIRST with the pre-computed total
    review_pages, dropped_sections, ref_placed = _build_review_pages(
        result, total_pages=total_pages, footnote_text=None, lang=lang  # footnote only on final page
    )

    # Recompute actual total now that review pages are known
    actual_total = len(review_pages) + (1 if has_overview else 0) + len(packed_pages)
    # If review came in SHORTER than the estimate, we must rebuild review chrome
    # (page footers show page/total). Rebuild review with correct total.
    if actual_total != total_pages:
        total_pages = actual_total
        review_pages, dropped_sections, ref_placed = _build_review_pages(
            result, total_pages=total_pages, footnote_text=None, lang=lang
        )

    # Append dropped sections to footnote
    if dropped_sections:
        footnote_parts.insert(0, _l10n(lang, "sections_omises", items=", ".join(dropped_sections[:3])))
    if regime_gap:
        footnote_parts.insert(
            0, _l10n(lang, "regime_warning", regime=regime_gap.get("regime", "?")))
    footnote_text = None
    if footnote_parts:
        footnote_text = " · ".join(footnote_parts) + _l10n(lang, "consultables")

    # Legal basis cascade: the articles grounding the analysis must be visible
    # on the deliverable. The review pages host the strip when they have room
    # (inside _build_review_pages); otherwise the overview page bottom;
    # otherwise the last visuals page, trimming the lowest-priority visual if
    # that page is full.
    rh, ref_block = 0, None
    if not ref_placed:
        rh, ref_els = _draw_reference_articles(result.get("retrieved_articles"), lang=lang)
        if rh:
            ref_block = (rh, ref_els)
    # If no host page has room, the strip will be re-rendered EXPANDED on its
    # own dedicated page below (bibliography rows, chrome carries the label —
    # iteration_04 vision QA: the label printed twice, "sous-titre dupliqué").

    # 2. Rebuild the LAST page with footnote if needed
    pages = list(review_pages)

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
        is_last_overview = (overview_page_idx == total_pages - 1)
        ov_page, ov_placed = _build_overview_page(
            overview_spec,
            page=overview_page_idx + 1,
            total=total_pages,
            footnote_text=footnote_text if is_last_overview else None,
            footnote_state=footnote_state if is_last_overview else None,
            node_links=node_links,
            lang=lang,
            ref_block=ref_block if not ref_placed else None,
        )
        pages.append(ov_page)
        ref_placed = ref_placed or ov_placed
    if ref_block and not ref_placed and packed_pages:
        last = packed_pages[-1]
        popped_late = []
        budget = USABLE - (34 if footnote_text else 0)
        while last and sum(_visual_block_height(v, h) for v, h, _ in last) + rh > budget:
            popped_late.append(last.pop())  # lowest-priority visual first
        if popped_late:
            dropped_visuals.extend(v for v, _, _ in popped_late)
            # The final page's footnote must reflect the late drop — and
            # the regime warning must still lead it (it qualifies the doc).
            parts = []
            if regime_gap:
                parts.append(_l10n(lang, "regime_warning",
                                   regime=regime_gap.get("regime", "?")))
            if dropped_sections:
                parts.append(_l10n(lang, "sections_omises", items=", ".join(dropped_sections[:3])))
            if dropped_visuals:
                parts.append(_l10n(lang, "visuels_omis", items=", ".join(
                    _as_dict(v).get("type", "?") for v in dropped_visuals[:5])))
            footnote_text = " · ".join(parts) + _l10n(lang, "consultables")

    for i, packed in enumerate(packed_pages):
        page_num = len(review_pages) + (1 if has_overview else 0) + i + 1
        is_last = (page_num == total_pages)
        pages.append(_build_visuals_page(
            packed, page=page_num, total=total_pages,
            footnote_text=footnote_text if is_last else None,
            footnote_state=footnote_state if is_last else None,
            lang=lang,
            ref_block=ref_block if not ref_placed and i == len(packed_pages) - 1 else None,
        ))

    if ref_block and not ref_placed and len(pages) < CAPS["max_total_pages"]:
        # No host had room for the legal basis (full review, no overview, no
        # visuals): dedicate a final page. Totals shift by one, so all chrome
        # is rebuilt with the corrected count.
        total_pages += 1
        review_pages, dropped_sections, _ = _build_review_pages(
            result, total_pages=total_pages, footnote_text=None, lang=lang)
        pages = list(review_pages)
        if has_overview:
            ov_page, _ = _build_overview_page(
                overview_spec, page=len(review_pages) + 1, total=total_pages,
                footnote_text=None, node_links=node_links, lang=lang)
            pages.append(ov_page)
        for i, packed in enumerate(packed_pages):
            page_num = len(review_pages) + (1 if has_overview else 0) + i + 1
            pages.append(_build_visuals_page(
                packed, page=page_num, total=total_pages,
                footnote_text=None, lang=lang))
        title = result.get("title", "Document juridique")
        basis_chrome = _page_chrome(
            title, _l10n(lang, "ref_basis"),
            plate_label=_l10n(lang, "plate_review", n=total_pages),
            page=total_pages, total=total_pages,
            footnote_text=footnote_text, lang=lang)
        _rh2, ref_els2 = _draw_reference_articles(
            result.get("retrieved_articles"), lang=lang,
            header=False, expanded=True)
        if _rh2:
            ref_block = (_rh2, ref_els2)
        pages.append(_assemble(basis_chrome + _layout_blocks([ref_block])))
        ref_placed = True

    # If last page overall is a review page (no overview, no visuals), rebuild it with footnote
    if not has_overview and not packed_pages and footnote_text and pages:
        # Rebuild the last review page: rerun review builder with footnote on last page
        review_pages, dropped_sections, ref_placed = _build_review_pages(
            result, total_pages=total_pages, footnote_text=footnote_text, lang=lang
        )
        pages = list(review_pages)

    # HARD CAP: never exceed the governor limit
    if len(pages) > CAPS["max_total_pages"]:
        # Truncate visuals from the end (review + overview are required)
        pages = pages[:CAPS["max_total_pages"]]

    # guard-dropped visuals are reported alongside budget-dropped ones —
    # the caller (app, eval runner) must see WHY content is missing
    return pages, list(dropped_visuals) + list(_guard_dropped), False




def _refusal_page(result, lang="fr"):
    """The coverage-gate deliverable: one page that says, plainly, that no
    grounded analysis exists. Better a flat refusal than a polished guess."""
    els = _page_chrome(
        _l10n(lang, "refusal_title"),
        _l10n(lang, "refusal_subtitle"),
        plate_label=_l10n(lang, "refusal_plate"),
        page=1, total=1, lang=lang,
    )
    y = USABLE_Y_TOP + 40
    # Red left bar: this is a stop signal, not a content page.
    els.append(_rect(MG, y, 6, 150, rx=0, fill=P["bad"]))
    body_lines = _wrap(result.get("refusal_reason") or _l10n(lang, "refusal_body"), 15, CW - 60)
    for i, ln in enumerate(body_lines[:5]):
        els.append(_t(MG + 30, y + 34 + i * 24, ln, 15, P["body"]))
    y += 34 + len(body_lines[:5]) * 24 + 30
    els.append(_t(MG + 30, y, _l10n(lang, "refusal_hint"), 11, P["mute"], italic=True))
    return _assemble(els)


def _procedure_page(result, lang="fr"):
    """One-page decision procedure: the question, the tree, per-outcome legal
    basis, caveats, and the firewall verdict. This is the lawyer's hand-drawn
    MAR tree as a product."""
    title = result.get("title", "Procédure")
    subtitle = result.get("subtitle") or _l10n(lang, "procedure_subtitle")
    footnote = None
    footnote_state = None
    fw = result.get("firewall_valid")
    if fw is True:
        footnote = _l10n(lang, "cites_verified")
        footnote_state = "ok"
    elif fw is False:
        footnote = _l10n(lang, "cites_failed")
        footnote_state = "warn"
    els = _page_chrome(title, subtitle, plate_label=_l10n(lang, "procedure_plate"),
                       page=1, total=1, footnote_text=footnote, lang=lang,
                       footnote_state=footnote_state)
    y = USABLE_Y_TOP
    # The firewall footnote sits in the page chrome just above the hairline.
    # Reserve its zone so notes/citations never render on top of it.
    y_bot = USABLE_Y_BOT - (34 if footnote else 0)

    # 1. The question being answered
    q = result.get("question", "")
    if q:
        qlines = _wrap(q, 13, CW - 40)[:4]
        qh = 38 + 18 * len(qlines)
        els.append(_rect(MG, y, CW, qh, rx=10, fill=P["card"], stroke=P["edge"]))
        els.append(_t(MG + 18, y + 22, _l10n(lang, "question_label"), 11, P["law"], bold=True))
        for i, ln in enumerate(qlines):
            els.append(_t(MG + 18, y + 42 + i * 18, ln, 13, P["ink"]))
        y += qh + 22

    # 2. The tree itself, scaled to fit the remaining space
    nodes = result.get("nodes", []) or []
    spec = {
        "nodes": [
            {"id": n.get("id"), "label": n.get("label", ""),
             "role": "question" if n.get("kind") == "question" else "outcome",
             "kind": n.get("outcome") or ""}
            for n in nodes
        ],
        "edges": result.get("edges", []) or [],
        "_auto_height": True,
        # The model validator caps trees at 14 nodes; the visuals cap (12)
        # must not apply here or the last outcomes vanish from the page.
        "_max_nodes": 20,
    }
    tree_h, tree_els = _dg_decision_tree(spec) if nodes else (0, "")

    # 3. Per-outcome legal basis
    cite_lines = []
    for n in nodes:
        if n.get("kind") != "outcome":
            continue
        # Group articles by code ("MAR art. 7.1, 17.1") so two citations of
        # the same act don't print the long code twice and overflow the line.
        by_code = {}
        for c in (n.get("citations") or [])[:2]:
            by_code.setdefault(c.get("code", "?"), []).append(c.get("article", "?"))
        refs = "; ".join(
            f"{code} art. {', '.join(dict.fromkeys(arts))}"
            for code, arts in by_code.items())
        # The model validator caps outcome labels at 100 chars, word-aligned;
        # a 60-char cut here re-broke them mid-phrase ("… (inexécution non —
        # Code civil art. 1224"). Keep the full label, then drop any dangling
        # connector the cap landed on ("… à l'intérêt procuré par").
        label = _strip_trailing_stopwords(_label_clean(n.get("label", ""), 100))
        cite_lines.append((label, refs if refs else "—"))
    cites_h = (24 + 18 * len(cite_lines)) if cite_lines else 0

    # 4. Caveats
    notes = [n for n in (result.get("notes") or []) if n][:3]
    notes_h = (26 + 16 * sum(len(_wrap(t, 10, CW - 30)) for t in notes)) if notes else 0

    # 5. Legend row (only for kinds actually used)
    used_kinds = {n.get("outcome") for n in nodes if n.get("kind") == "outcome"}
    used_kinds.discard(None)
    legend_h = 34 if used_kinds else 0

    avail = y_bot - y - cites_h - notes_h - legend_h - 20
    scale = min(1.0, avail / tree_h) if tree_h else 1.0
    if tree_h:
        ty = y + max(0.0, (avail - tree_h * scale) / 2)
        # No MG in the translate: _dg_flowchart already lays out with MG
        # offsets — re-adding it pushes the widest layer off the page edge.
        els.append(f'<g transform="translate(0,{ty}) scale({scale})">{tree_els}</g>')
        y = y_bot - cites_h - notes_h - legend_h - 16

    if used_kinds:
        lx = MG
        for kind in ("prohibition", "obligation", "right", "no_obligation"):
            if kind not in used_kinds:
                continue
            col = _OUTCOME_KIND_COLORS[kind]
            els.append(_rect(lx, y + 4, 14, 14, rx=4, fill=P["card"], stroke=col, sw=2,
                             dash="6 4" if kind == "no_obligation" else None))
            els.append(_t(lx + 20, y + 15, _l10n(lang, f"leg_{kind}"), 11, P["body"]))
            lx += 20 + 8 * len(_l10n(lang, f"leg_{kind}")) + 34
        y += legend_h

    if cite_lines:
        y += 6
        els.append(_t(MG, y + 10, _l10n(lang, "citations_outcome"), 11, P["law"], bold=True))
        yy = y + 30
        for label, refs in cite_lines[:8]:
            # 130 chars ≈ 650px at font 10 serif-italic; 110 cut the second
            # article reference off two-citation outcomes ("… art. 7.1…").
            els.append(_t(MG + 4, yy, _truncate(f"{label} — {refs}", 130), 10, P["law"], SERIF, italic=True))
            yy += 18
        y = yy

    if notes and y + notes_h < y_bot:
        y += 8
        els.append(_t(MG, y + 8, _l10n(lang, "notes_label"), 11, P["mute"], bold=True))
        yy = y + 24
        for t in notes:
            for ln in _wrap(t, 10, CW - 30)[:2]:
                els.append(_t(MG + 4, yy, ln, 10, P["mute"], italic=True))
                yy += 16
    return _assemble(els)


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
