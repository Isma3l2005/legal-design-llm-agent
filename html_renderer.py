"""
Rich HTML renderer for the Legal Design folio — SAME source data as the PDF
(`result`, the validated ContractSynthesis), but rendered as native HTML/CSS.

Key difference from the PDF path: diagrams are drawn as HTML/CSS (diagram-design
style: 4px grid, one accent, hairline borders, no shadows) instead of embedding
the PDF's SVG pages. The text structure (summary, sections, risk chips) and the
firewall review are identical because they consume the same `result`.

The output is a single self-contained .html file (downloadable, offline, with a
print-to-PDF button).
"""
import re
import xml.sax.saxutils as _xu


def _e(s):
    return _xu.escape(str(s or ""), {'"': "&quot;", "'": "&apos;"})


def _visuals_html(result):
    """Render all proposed visuals as inline SVG in the diagram-design style."""
    from html_diagrams import render_visual
    visuals = result.get("visuals", []) or []
    blocks = []
    for idx, v in enumerate(visuals[:6]):
        t = v.get("type", "")
        svg = render_visual(v, f"v{idx}")
        if not svg:
            continue
        why = f'<div class="vis-why">{_e(v.get("why", ""))}</div>' if v.get("why") else ""
        blocks.append(
            f'<div class="vis"><div class="vis-hd">{_e(t.replace("_", " ").upper())}</div>{why}{svg}</div>'
        )
    return "".join(blocks)


# ── Review intelligente (firewall) ───────────────────────────────────────
def _review_html(result, details):
    """Render the citation firewall as a clear, non-technical review section."""
    citations = result.get("citations", []) or []
    details = details or []
    alerts = result.get("legal_alerts", []) or []

    # Build a lookup: (code, article) -> detail
    detail_map = {}
    for d in details:
        detail_map[(d.get("code"), d.get("article"))] = d

    all_valid = bool(details) and all(d.get("valid") for d in details)
    verdict_cls = "ok" if all_valid else "ko"
    verdict_txt = "Citations validées" if all_valid else "Citations invalides — vérifiez"
    # Claim-grounding score (P1) rides on the same verdict line.
    g = result.get("grounding") or {}
    if g.get("claims_total"):
        verdict_txt += (f' · {g.get("claims_supported", 0)}/{g["claims_total"]} '
                        f'affirmations sourcées')
    # Number/date flags (P0): deterministic diff vs the source contract.
    num_warns = result.get("number_warnings") or []
    if num_warns:
        items = "".join(
            f'<div class="alert">Chiffre à vérifier : <b>{_e(w.get("value"))}</b> — absent du contrat source. (« {_e(w.get("context", ""))} »)</div>'
            for w in num_warns[:6]
        )
        numbers_html = f'<div class="review-alerts"><h4>Chiffres à vérifier</h4>{items}</div>'
    else:
        numbers_html = ""

    rows = ""
    for d in details:
        lbl = f"{_e(d.get('code'))} · Art. {_e(d.get('article'))}"
        ok = bool(d.get("valid"))
        checks = []
        checks.append(f'<span class="chk {"pass" if d.get("exists") else "fail"}">Existence</span>')
        checks.append(f'<span class="chk {"pass" if d.get("retrieved") else "fail"}">Récupération RAG</span>')
        checks.append(f'<span class="chk {"pass" if d.get("quote_valid") else "fail"}">Citation exacte</span>')
        reason = _e(d.get("quote_error", "")) if not ok else ""
        reason_html = '<div class="cit-reason">' + reason + '</div>' if reason else ""
        rows += (
            f'<div class="cit {"ok" if ok else "ko"}">'
            f'<div class="cit-hd">{lbl}<span class="tag {"ok" if ok else "ko"}">{"vérifiée" if ok else "anomalie"}</span></div>'
            f'<div class="cit-checks">{"".join(checks)}</div>'
            + reason_html + '</div>'
        )

    alerts_html = ""
    if alerts:
        alert_items = "".join(f'<div class="alert">{_e(a)}</div>' for a in alerts)
        alerts_html = f'<div class="review-alerts"><h4>Incohérences signalées</h4>{alert_items}</div>'

    # If there are citations but no details (e.g. firewall not run), note it.
    if citations and not details:
        rows = '<div class="cit"><div class="cit-hd">Vérification non exécutée dans cette session.</div></div>'

    return (
        f'<section class="review">'
        f'<div class="verdict {verdict_cls}">{verdict_txt}</div>'
        f'{rows}'
        f'{numbers_html}'
        f'{alerts_html}'
        f'</section>'
    )


# ── Page structure ───────────────────────────────────────────────────────
_CSS = """
:root {
  --ink:#1A1D21; --body:#3D4147; --mute:#5A6472; --rule:#E4E2DC;
  --card:#FFFFFF; --paper:#F7F6F2; --law:#1F3A5F; --bad:#9B1C1C;
  --warn:#5D6C7E; --ok:#166534; --accent-soft:#EEF2F7;
  --sans:'Inter',-apple-system,'Helvetica Neue','Segoe UI',Arial,sans-serif;
  --serif:'New York','Charter',Georgia,serif;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--paper);color:var(--body);font-family:var(--sans);font-size:14px;line-height:1.6;padding:0 0 60px}
.header{position:sticky;top:0;z-index:10;background:rgba(255,255,255,.95);backdrop-filter:blur(8px);border-bottom:1px solid var(--rule);padding:18px 32px}
.header h1{font-family:var(--serif);font-weight:700;font-size:26px;color:var(--ink);letter-spacing:-.01em}
.header .rule{height:3px;width:56px;background:var(--law);border-radius:2px;margin-top:8px}
.header .sub{font-size:12.5px;color:var(--mute);margin-top:8px}
.toolbar{max-width:1180px;margin:22px auto 0;padding:0 24px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.toolbar .btn{border:1px solid var(--law);background:var(--law);color:#fff;border-radius:8px;padding:10px 18px;font:600 13px var(--sans);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:8px}
.toolbar .btn.ghost{background:#fff;color:var(--law)}
.layout{max-width:1180px;margin:24px auto;padding:0 24px}
.col-h{font-family:var(--serif);font-size:20px;color:var(--ink);margin:26px 0 14px;display:flex;align-items:center;gap:10px}
.col-h .tag{font:600 10.5px var(--sans);color:var(--law);background:var(--accent-soft);border-radius:999px;padding:4px 11px;text-transform:uppercase;letter-spacing:.06em}
.panel{background:var(--card);border:1px solid var(--rule);border-radius:12px;padding:20px;margin-bottom:16px}
.summary{border-left:3px solid var(--law)}
.summary h3{font-family:var(--serif);font-size:16px;color:var(--law);margin-bottom:8px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:20px}
.chip{border:1px solid var(--rule);background:#fff;border-radius:999px;padding:6px 14px;font:500 12px var(--sans);color:var(--body)}
.chip.high{border-color:var(--bad);color:var(--bad);background:#FBF1F1}
.chip.medium{border-color:var(--warn);color:var(--warn)}
.section{display:flex;gap:16px;background:var(--card);border:1px solid var(--rule);border-radius:12px;padding:20px;margin-bottom:14px;scroll-margin-top:90px}
.sec-no{flex:none;width:42px;height:42px;border-radius:10px;background:var(--law);color:#fff;font:700 15px var(--sans);display:flex;align-items:center;justify-content:center}
.section h3{font-family:var(--serif);font-size:18px;color:var(--ink);margin-bottom:8px}
.section p{font-size:13.5px;color:var(--body)}
.kps{margin-top:12px;padding-left:20px}
.kps li{font-size:13px;color:var(--body);margin:5px 0}

/* ── Claims grounding (P1) ── */
.claims{margin-top:12px;border-top:1px dashed var(--rule);padding-top:10px}
.claim{border-left:3px solid var(--rule);padding:6px 0 6px 12px;margin:8px 0}
.claim.ok{border-left-color:var(--ok)}
.claim.ko{border-left-color:var(--bad)}
.claim-hd{font-size:13px;color:var(--ink);display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.claim-quote{font-family:var(--serif);font-style:italic;font-size:12px;color:var(--mute);margin-top:4px}
.claim-refs{font-size:11px;color:var(--law);margin-top:3px}

/* ── Diagrams (HTML/CSS, diagram-design style) ── */
.diagram{background:#fff;border:1px solid var(--rule);border-radius:8px;padding:16px;margin-top:10px}
.vis{margin-bottom:22px}
.vis-hd{font:600 11px var(--sans);color:var(--law);letter-spacing:.1em;text-transform:uppercase}
.vis-why{font-size:11.5px;color:var(--mute);font-style:italic;margin:4px 0}
.fc-row{display:flex;gap:12px;justify-content:center;flex-wrap:wrap;padding:4px 0}
.fc-node{border:1px solid var(--rule);border-radius:8px;padding:10px 16px;font:600 12px var(--sans);color:var(--ink);background:#fff;min-width:90px;text-align:center}
.fc-node.focal{border-color:var(--law);background:var(--accent-soft);color:var(--law)}
.fc-node.decision{border-radius:50px;border-color:var(--law)}
.fc-arrow{display:flex;flex-direction:column;align-items:center;gap:0;color:var(--mute)}
.tl{display:flex;gap:8px;align-items:flex-start;overflow-x:auto;padding-bottom:8px}
.tl-item{flex:none;width:110px;text-align:center;position:relative;padding-top:26px}
.tl-dot{width:12px;height:12px;border-radius:50%;background:var(--law);display:block;margin:0 auto 8px}
.tl-item.future .tl-dot{background:#fff;border:2px solid var(--law)}
.tl-item.current .tl-dot{background:var(--warn)}
.tl-date{font:600 10px var(--sans);color:var(--ink)}
.tl-label{font-size:10px;color:var(--mute);margin-top:4px}
.rm{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.rm-col{background:var(--accent-soft);border-radius:8px;padding:12px}
.rm-col.high{background:#FBF1F1}
.rm-hd{font:700 11px var(--sans);letter-spacing:.08em;text-transform:uppercase;margin-bottom:10px;color:var(--ink)}
.rm-card{border:1px solid var(--rule);background:#fff;border-radius:8px;padding:10px;margin-bottom:8px}
.rm-name{font:600 12px var(--sans);color:var(--ink)}
.rm-desc{font-size:11px;color:var(--mute);margin-top:4px}
.rm-dead{font-size:10.5px;color:var(--warn);margin-top:4px}
.ck-row{display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--rule)}
.ck-box{flex:none;width:20px;height:20px;border:1px solid var(--rule);border-radius:5px;display:flex;align-items:center;justify-content:center;font-size:12px;color:#fff}
.ck-box.on{background:var(--ok);border-color:var(--ok)}
.ck-label{flex:1;font-size:13px;color:var(--body)}
.ck-dead{font-size:11px;color:var(--warn)}
.tb{width:100%;border-collapse:collapse}
.tb th{background:var(--ink);color:#F0EEE2;font:600 10.5px var(--sans);text-align:left;padding:9px 12px;letter-spacing:.06em;text-transform:uppercase}
.tb td{padding:9px 12px;border-top:1px solid var(--rule);font-size:12.5px}
.tb tr:nth-child(even) td{background:var(--accent-soft)}
.wf{display:flex;gap:10px;align-items:flex-end;height:150px}
.wf-col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%}
.wf-bar{width:100%;border-radius:4px 4px 0 0;display:flex;align-items:flex-start;justify-content:center;padding-top:4px;font:600 9px var(--sans);color:#fff}
.wf-bar.base{background:var(--law)}.wf-bar.positive{background:var(--ok)}.wf-bar.negative{background:var(--bad)}.wf-bar.total{background:var(--ink)}.wf-bar.neutral{background:var(--warn)}
.wf-label{font-size:9.5px;color:var(--mute);text-align:center;margin-top:6px}

/* ── Review intelligente ── */
.review{margin-top:10px}
.verdict{display:flex;align-items:center;gap:10px;border-radius:10px;padding:16px 20px;font:700 15px var(--serif);margin-bottom:14px}
.verdict.ok{background:rgba(31,58,95,.07);border:1px solid rgba(31,58,95,.25);color:var(--law)}
.verdict.ko{background:rgba(155,28,28,.06);border:1px solid rgba(155,28,28,.3);color:var(--bad)}
.cit{border:1px solid var(--rule);border-radius:10px;background:#fff;padding:12px 16px;margin-bottom:10px}
.cit.ok{border-left:3px solid var(--ok)}
.cit.ko{border-left:3px solid var(--bad)}
.cit-hd{display:flex;align-items:center;gap:10px;font:700 13px var(--sans);color:var(--ink);flex-wrap:wrap}
.tag{font:600 10.5px var(--sans);border-radius:999px;padding:3px 9px}
.tag.ok{color:var(--ok);background:rgba(22,101,52,.08)}
.tag.ko{color:var(--bad);background:rgba(155,28,28,.08)}
.cit-checks{display:flex;gap:14px;margin-top:10px;font-size:11.5px;color:var(--mute);flex-wrap:wrap}
.chk{padding:2px 8px;border-radius:999px;font-weight:600}
.chk.pass{color:var(--ok);background:rgba(22,101,52,.08)}
.chk.fail{color:var(--bad);background:rgba(155,28,28,.08)}
.cit-reason{margin-top:8px;font-size:12px;color:var(--bad)}
.review-alerts{margin-top:14px}
.review-alerts h4{font-family:var(--serif);font-size:16px;color:var(--ink);margin-bottom:8px}
.alert{border:1px solid rgba(180,83,9,.35);background:rgba(180,83,9,.06);color:#8A5A00;border-radius:8px;padding:10px 14px;font-size:12.5px;margin-bottom:8px}
.footnote{max-width:1180px;margin:0 auto;padding:0 24px;font-size:11.5px;color:var(--mute)}
@media print{
  .header,.toolbar{display:none}
  .layout{padding:0}
  .page{break-inside:avoid}
  body{background:#fff;padding:0}
}
"""


def _claims_block(sec):
    """Per-section claims with their grounding verdict (P1): supported claims
    show their verbatim quote + article refs; unsupported/unsourced ones show
    a visible 'non vérifiée' mark instead of passing silently."""
    sec_claims = [c for c in (sec.get("claims") or []) if isinstance(c, dict)]
    if not sec_claims:
        return ""
    rows = ""
    for c in sec_claims:
        refs = ", ".join(c.get("cited") or []) or "—"
        if c.get("sources") and c.get("supported"):
            cls, tag = "ok", "vérifiée"
            quote_html = (f'<div class="claim-quote">« {_e(c.get("quote", ""))} »</div>'
                          if c.get("quote") else "")
        elif c.get("sources"):
            cls, tag, quote_html = "ko", "citation non vérifiée", ""
        else:
            cls, tag, quote_html = "ko", "non sourcée", ""
        rows += (
            f'<div class="claim {cls}">'
            f'<div class="claim-hd">{_e(c.get("text", ""))}'
            f'<span class="tag {cls}">{tag}</span></div>'
            f'{quote_html}'
            f'<div class="claim-refs">{_e(refs)}</div></div>'
        )
    return f'<div class="claims">{rows}</div>'


def build_rich_html(result, details=None, lang="fr"):
    """Build a self-contained native HTML document from the SAME source data
    as the PDF (`result`), with HTML/CSS diagrams and an intelligent firewall
    review section. `details` = firewall output (list of citation checks)."""
    title = _e(result.get("title", "Document juridique"))
    subtitle = _e(result.get("subtitle", "Analyse simplifiée — vue pour le client"))
    summary = _e(result.get("summary", ""))
    sections = result.get("sections", []) or []
    chips = result.get("risk_chips", []) or []

    sections_html = ""
    for i, sec in enumerate(sections, 1):
        kps = sec.get("key_points", []) or []
        kp_html = ""
        if kps:
            items = "".join(f"<li>{_e(k)}</li>" for k in kps)
            kp_html = f"<ul class='kps'>{items}</ul>"
        # Claims with their grounding (P1): supported claims show their
        # article ref + verbatim quote; unsupported/unsourced ones show a
        # visible "non vérifiée" mark instead of passing silently.
        claims_block = _claims_block(sec)
        sections_html += (
            f'<article class="section" id="sec-{i:02d}">'
            f'<div class="sec-no">{i:02d}</div>'
            f'<div><h3>{_e(sec.get("title", ""))}</h3><p>{_e(sec.get("text", ""))}</p>{kp_html}{claims_block}</div>'
            f'</article>'
        )

    chips_html = ""
    if chips:
        items = "".join(
            f'<span class="chip {_e(c.get("level", "medium"))}">{_e(c.get("label", ""))}</span>'
            for c in chips
        )
        chips_html = f'<div class="chips">{items}</div>'

    summary_html = f'<div class="panel summary"><h3>RÉSUMÉ</h3><p>{summary}</p></div>' if summary else ""
    visuals_html = _visuals_html(result)
    review_html = _review_html(result, details)

    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title} — Legal Design Agent</title>
<style>{_CSS}</style>
</head>
<body>
<header class="header">
  <h1>{title}</h1>
  <div class="rule"></div>
  <div class="sub">{subtitle}</div>
</header>

<div class="toolbar">
  <button class="btn" onclick="window.print()">⬇ Imprimer / PDF</button>
  <span class="btn ghost">Vue interactive — même source que le PDF</span>
</div>

<div class="layout">
  <h2 class="col-h">Synthèse <span class="tag">résumé</span></h2>
  {summary_html}
  {chips_html}

  <h2 class="col-h">Analyse structurée <span class="tag">sections</span></h2>
  {sections_html}

  <h2 class="col-h">Diagrammes <span class="tag">HTML/CSS</span></h2>
  {visuals_html}

  <h2 class="col-h">Vérification des citations <span class="tag">firewall</span></h2>
  {review_html}
</div>

<div class="footnote">Confidential — Generated analysis, not legal advice.</div>
</body>
</html>"""


def html_download_bytes(html_text):
    return html_text.encode("utf-8")
