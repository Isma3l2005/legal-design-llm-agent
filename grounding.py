"""
Grounding utilities — evidence-bound generation support (UPGRADE_REPORT P0/P1).

All deterministic (zero LLM, zero network, zero Qdrant):

1. Numbered evidence spans: retrieval results become [L1]..[Ln] blocks that the
   generation prompt presents as the only citable sources, with a span registry
   the renderer and the firewall can resolve later.
2. Quote verification: the firewall's core-substring semantics, extracted so
   claim-level grounding can be checked without a Qdrant round-trip (retrieved
   articles exist by construction; the quote check is the load-bearing part).
3. Claim grounding: a ContractSynthesis-shaped dict has its `claims` verified
   against the span registry; citations are derived from the verified pairs —
   grounding by construction, since no claim-level citation exists unless the
   quote was actually copied from the cited article — plus a folio grounding
   score.
4. Number/date diff (report F6): factual figures in the generated prose
   (amounts, percentages, durations, years) absent from the source contract are
   flagged. Flag, don't block.
5. Output-language validation (replaces the anti-Chinese prompt patches).
"""
import re
from typing import Any, Dict, List, Optional, Tuple


# ── 1. Numbered evidence spans ───────────────────────────────────────────

def numbered_context(
    retrieved: List[Dict[str, Any]],
    head_chars: int = 1200,
) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    """Render retrieved articles as numbered spans [L1]..[Ln]; return the
    context block plus the span registry.

    The registry maps span id -> {code, article, text, score}. `text` is the
    FULL article text: the model sees head + matched chunk, but the quote is
    checked against the full article, so a quote from any visible part
    verifies while an invented one does not.
    """
    spans: Dict[str, Dict[str, Any]] = {}
    blocks: List[str] = []
    for i, r in enumerate(retrieved or [], 1):
        sid = f"L{i}"
        full = str(r.get("text", "") or "")
        head = full[:head_chars]
        chunk = str(r.get("chunk_text", "") or "")
        if (chunk and len(full) > head_chars
                and len(full) > len(chunk) + 300
                and chunk.strip() not in head):
            head = full[:700]
            block = (f"[{sid}] {r['code']} Art. {r['article']}\n{head}\n"
                     f"[... passage pertinent de l'article ...]\n{chunk}")
        else:
            block = f"[{sid}] {r['code']} Art. {r['article']}\n{head}"
        blocks.append(block)
        spans[sid] = {
            "code": r["code"],
            "article": r["article"],
            "text": full,
            "score": r.get("score", 0.0),
        }
    context = "\n\n".join(blocks) if blocks else "Aucun article pertinent trouve."
    return context, spans


# ── 2. Quote verification (firewall check-3 semantics, no Qdrant) ────────
def quote_in_text(quote: str, text: str) -> bool:
    """Normalized core-substring match: strip all non-alphanumerics, then
    require the exact core of the quote inside the text. Mirrors the
    firewall's Type-B / Trojan-Horse semantics:
      - short quotes (<20 normalized chars) must match exactly;
      - longer quotes pass on their core (first/last 10 chars ignored) or on
        a 40-char window around the middle.
    """
    q_norm = re.sub(r"\W+", "", (quote or "").lower())
    t_norm = re.sub(r"\W+", "", (text or "").lower())
    if not q_norm or not t_norm:
        return False
    # A quote fully contained in the text is definitionally verbatim — try
    # this first at ANY length (the 20-35 normalized-char band otherwise
    # falls between the short-exact and core-80% branches and would reject
    # perfectly copied short sentences).
    if q_norm in t_norm:
        return True
    if len(q_norm) < 20:
        return False
    core = q_norm[10:-10]
    if len(core) > 15 and core in t_norm:
        return True
    mid = len(q_norm) // 2
    window = q_norm[mid - 20:mid + 20]
    return len(window) >= 30 and window in t_norm


# ── 3. Claim grounding ───────────────────────────────────────────────────
# Claims stating a legal RULE must carry sources (schema-enforced);
# montant/duree/condition often restate CONTRACT facts and "risque" is
# judgment — those may stay unsourced and render visibly unverified.
LEGAL_EFFECT_KINDS = {"obligation", "interdiction"}


def filter_model_citations(citations, retrieved_articles) -> List[Dict[str, Any]]:
    """Keep a model-emitted citation ONLY if it would pass the firewall on
    its own: the (code, article) must be in the retrieved set AND the quote
    must appear in that article's text. P4a iteration 03 (bail_02): the two
    rule-claims that failed quote verification resurfaced as top-level
    citations with contract text as their 'quote' — the app firewall then
    rejected them and dragged the folio verdict down. Deriving trust by
    construction beats filtering at display time."""
    from phase1_pipeline import normalize_citation  # local: avoids cycles
    retrieved_map: Dict[tuple, str] = {}
    for a in retrieved_articles or []:
        nc, na = normalize_citation(a.get("code", ""), a.get("article", ""))
        retrieved_map[(nc, na)] = a.get("text", "") or ""
    kept = []
    for c in citations or []:
        quote = str(c.get("exact_quote_from_context") or "").strip()
        if not quote:
            continue
        if re.fullmatch(r"[CL]\d{1,2}", str(c.get("code") or "").strip()):
            continue  # span id misused as a code
        nc, na = normalize_citation(c.get("code", ""), c.get("article", ""))
        text = retrieved_map.get((nc, na))
        if text and quote_in_text(quote, text):
            # display hygiene: the model sometimes writes "Art. 1641" in the
            # article field; keep the raw ref out of the folio
            art = re.sub(r"^\s*art(icle)?\.?\s+", "",
                         str(c.get("article") or ""), flags=re.IGNORECASE)
            kept.append({"code": c.get("code", ""), "article": art,
                         "exact_quote_from_context": quote})
    return kept


# P3: a quote shorter than this (normalized chars) can never REBIND a claim
# to a span — a lone amount or a 3-word fragment must not ground a claim by
# itself (the numbers guard tracks figures separately).
SALVAGE_MIN_QUOTE_CHARS = 25


def _span_label(span: Dict[str, Any]) -> str:
    if span.get("kind") == "clause":
        return f"Contrat · {span['article']}"
    return ref_label({"code": span["code"], "article": span["article"]})


def _salvage_order(sids):
    """Clause spans first, in document order (contract facts are the common
    repair), then law spans by index."""
    def key(sid):
        m = re.match(r"^([CL])(\d+)$", sid)
        return (0 if sid.startswith("C") else 1,
                int(m.group(2)) if m else 9999)
    return sorted(sids, key=key)


def ground_claims(result: Dict[str, Any], spans: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Verify each claim's (sources, quote) against the span registry, derive
    firewall citations from the verified pairs, and annotate the dict in place.

    For every claim:
      - sources resolve to (code, article) via the span registry;
      - the quote must be found (core-substring) in the cited article's text;
      - P3 REPAIR when verification fails (iteration_03 measured the failure:
        rule claims citing [L#] but copying the CONTRACT's sentence — the
        quote is verbatim, only the source binding is wrong):
          * REBIND — the quote matches another span verbatim (contract clause
            first, then any law article): the sources are rewritten to the
            span that actually verifies, and the claim is genuinely grounded
            by construction;
          * DOWNGRADE — the quote matches nothing (or is a trivial fragment):
            sources are stripped and the claim renders "non vérifiée" rather
            than falsely sourced. A stripped obligation/interdiction claim
            also loses its legal-effect kind (the schema — and the reader —
            refuse an unsourced rule), with the original kind kept in the
            `repair` audit trail.
      - a claim is `supported` iff a cited span verifies its quote (after
        repair). `claims_unsupported` is therefore 0 by construction; the
        honest residual is `claims_downgraded`.

    Verified pairs become citations ({code, article, exact_quote_from_context})
    — the exact shape `firewall()` consumes — so the app-level firewall
    re-checks them against Qdrant with zero new logic.

    Returns the grounding summary also stored at result["grounding"].
    """
    derived: List[Dict[str, Any]] = []
    total = supported = unsourced = unsupported = 0
    rebound_clause = rebound_law = downgraded = 0

    for sec in result.get("sections", []) or []:
        if not isinstance(sec, dict):
            continue
        for claim in (sec.get("claims") or []):
            if not isinstance(claim, dict):
                continue
            total += 1
            sources = [str(s).strip().upper() for s in (claim.get("sources") or [])
                       if str(s).strip()]
            quote = str(claim.get("quote", "") or "").strip()
            orig_sources = list(sources)
            # Resolve cited spans for the renderer's basis line. P2a: spans
            # come in two kinds — law articles ([L#], the only firewall-
            # citable source) and the contract's own clauses ([C#]).
            claim["cited"] = [_span_label(spans[sid]) for sid in sources
                              if sid in spans]
            claim_ok = False
            if quote and sources:
                for sid in sources:
                    span = spans.get(sid)
                    if span and quote_in_text(quote, span["text"]):
                        claim_ok = True
                        if span.get("kind") != "clause":
                            derived.append({
                                "code": span["code"],
                                "article": span["article"],
                                "exact_quote_from_context": quote,
                                "_span": sid,
                            })
                        break
            # ── P3 gate: the quote failed against every CITED span. Before
            # damning the claim, bind it to the span it was actually copied
            # from (repair); only when nothing verifies is it declassified
            # to honestly-unverified (downgrade).
            if not claim_ok and quote:
                q_len = len(re.sub(r"\W+", "", quote.lower()))
                if q_len >= SALVAGE_MIN_QUOTE_CHARS:
                    excluded = set(sources)
                    for sid in _salvage_order([s for s in spans
                                               if s not in excluded]):
                        span = spans[sid]
                        if quote_in_text(quote, span.get("text") or ""):
                            to_kind = ("clause" if span.get("kind") == "clause"
                                       else "law")
                            claim["repair"] = {
                                "action": "rebind",
                                "from": orig_sources,
                                "to": [sid],
                                "to_kind": to_kind,
                            }
                            sources = [sid]
                            claim["sources"] = [sid]
                            claim["cited"] = [_span_label(span)]
                            claim_ok = True
                            if to_kind == "clause":
                                rebound_clause += 1
                            else:
                                rebound_law += 1
                                derived.append({
                                    "code": span["code"],
                                    "article": span["article"],
                                    "exact_quote_from_context": quote,
                                    "_span": sid,
                                })
                            break
            if not claim_ok and orig_sources:
                claim["repair"] = {
                    "action": "downgrade",
                    "failed_sources": orig_sources,
                    "failed_kind": claim.get("kind"),
                }
                sources = []
                claim["sources"] = []
                claim["cited"] = []
                if claim.get("kind") in LEGAL_EFFECT_KINDS:
                    # The schema refuses an unsourced rule — declassifying
                    # the kind IS the downgrade: the sentence stays on the
                    # folio as unverified information, never as legal effect.
                    claim["kind"] = None
                downgraded += 1
            claim["supported"] = claim_ok
            if not sources:
                unsourced += 1
            elif claim_ok:
                supported += 1
            else:
                unsupported += 1

    # Derived citations (verified pairs) first, then model-emitted ones,
    # deduped. A model-emitted citation WITHOUT a verbatim quote can never
    # pass the firewall's quote check — observed live (2026-08-30): 4 bare
    # article refs dragged the folio verdict to "Citations invalides" while
    # carrying zero information (the per-claim marks already show what is
    # ungrounded). Drop the quoteless ones. The article FIELD is also
    # cleaned: the model sometimes emits "Art. 1641" as the value, which the
    # folio then prints as "Code civil · art. Art. 1641" (the firewall
    # normalizes for matching, but the renderer shows the raw field).
    # Model-emitted citations must self-verify against what was actually
    # retrieved (existence + retrieval + quote) — anything else can never
    # pass the app firewall and only drags the folio verdict down. The
    # per-claim marks already carry the unverified content.
    retrieved_flat = []
    for sid, span in spans.items():
        if span.get("kind") != "clause":
            retrieved_flat.append({"code": span.get("code"),
                                       "article": span.get("article"),
                                       "text": span.get("text", "")})
    model_cited = filter_model_citations(
        result.get("citations") or [], retrieved_flat)
    merged: List[Dict[str, Any]] = []
    seen = set()
    for cit in derived + model_cited:
        key = (cit.get("code"), cit.get("article"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(cit)
    result["citations"] = merged[:24]

    # Risk-chip sources resolve to display refs (no quote check — P3).
    for chip in result.get("risk_chips", []) or []:
        if not isinstance(chip, dict):
            continue
        refs = [
            ref_label({"code": spans[sid]["code"], "article": spans[sid]["article"]})
            for sid in [str(s).strip().upper() for s in (chip.get("sources") or [])]
            if sid in spans
        ]
        if refs:
            chip["basis_refs"] = refs

    summary = {
        "claims_total": total,
        "claims_supported": supported,
        "claims_unsupported": unsupported,
        "claims_unsourced": unsourced,
        # P3 audit trail — the repair machinery must be VISIBLE in the
        # numbers, never a silent metric improvement.
        "claims_rebound_clause": rebound_clause,
        "claims_rebound_law": rebound_law,
        "claims_downgraded": downgraded,
        "score": round(supported / total, 2) if total else None,
    }
    result["grounding"] = summary
    return summary


def display_article(code: str, article: str) -> str:
    """Display form of a normalized article key — re-inserts the dashes the
    corpus keys dropped. P4a vision round: the folio printed 'art. L14541'
    and the reviewer read it as malformed; the client-facing form is
    'L. 145-41'. Heuristic, display-only (matching stays normalized):
      - Code de commerce style: L/R/A + 3 digits + rest  →  'L. 145-41'
      - Code civil style: >= 5 digits                    →  '1231-1'
      - everything else passes through ('1709', '17').
    """
    a = str(article or "").strip()
    m = re.fullmatch(r"([LRA])(\d{3})(\d{1,3})", a)
    if m:
        return f"{m.group(1)}. {m.group(2)}-{m.group(3)}"
    if re.fullmatch(r"\d{5,}", a):
        return f"{a[:-1]}-{a[-1]}"
    return a


def ref_label(ref: Dict[str, Any]) -> str:
    return (f"{ref.get('code', '?')} · art. "
            f"{display_article(ref.get('code', '?'), ref.get('article', '?'))}")


# ── 4. Number/date grounding (F6) ────────────────────────────────────────
# A generated number is checked only when a unit of account, a percent sign or
# a duration word sits next to it. Plain counters ("3 sections") and derived
# timeline labels ("J+1095") are not flagged.
_FACTUAL_PATTERNS = [
    # 1 000 000 € / 450 € / EUR 100 000 / 100 000 euros — any size, both
    # orders. Bare amounts matter: "450 €" against a source that only holds
    # "450 000 €" is a live truncation mutation (P4a vision round, fc_02).
    r"(?P<v>\d{1,3}(?:[\s\u00A0\u202F.]\d{3})*(?:,\d+)?)\s*(?:€|EUR|euros?)",
    r"(?:€|EUR)\s*(?P<v>\d{1,3}(?:[\s\u00A0\u202F.]\d{3})*(?:,\d+)?)",
    r"(?P<v>\d+(?:[.,]\d+)?)\s?(?:%|pour ?cents?|pourcents?)",
    r"\b(?P<v>\d+)\s*(?:jours?(?:\s+francs)?|mois|ans?|ann[ée]es?|semaines?|heures?|exercices?)\b",
    r"\b(?P<v>19\d{2}|20\d{2})\b",  # years
]

_WORD_NUMS = {
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11,
    "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
    "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50,
    "soixante": 60, "cent": 100, "mille": 1000, "million": 1000000,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12,
    "twenty": 20, "thirty": 30, "sixty": 60, "hundred": 100,
    "thousand": 1000, "million": 1000000,
}


def _canon_num(raw: str) -> Optional[str]:
    """'1 000 000' -> '1000000'; '12,5' -> '12.5'; '3' -> '3'."""
    s = (raw or "").replace("\u00A0", "").replace("\u202F", "").replace(" ", "")
    if not s:
        return None
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    s = s.replace(",", ".")
    try:
        f = float(s)
    except ValueError:
        return None
    return str(int(f)) if f == int(f) else str(f)


def source_number_sets(source_text: str):
    """Two sets of legitimately-sourced numbers:

    - full: every COMPLETE numeric value in the source (grouped amounts,
      standalone integers, decimals, word numbers). A generated
      currency-anchored amount must match HERE — '450 €' when the source
      only contains '450 000 €' is the truncation mutation the P4a vision
      round caught on a live folio (summary said 450 €, body said 450 000 €);
      the fragment '450' must NOT rescue it.
    - all: full + digit-run fragments ('450 000' also yields '450' and
      '000'), which keep durations and unit-free mentions lenient.
    """
    full: set = set()
    num_re = r"\d{1,3}(?:[\s\u00A0\u202F.]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"
    for m in re.finditer(num_re, source_text or ""):
        c = _canon_num(m.group(0))
        if c is not None:
            full.add(c)
    low = (source_text or "").lower()
    for w, v in _WORD_NUMS.items():
        if re.search(rf"\b{w}\b", low):
            full.add(str(v))
    all_vals = set(full)
    for m in re.finditer(num_re, source_text or ""):
        for g in re.findall(r"\d+", m.group(0)):
            all_vals.add(g)
            cg = _canon_num(g)
            if cg is not None and cg != g:
                all_vals.add(cg)
    return full, all_vals


def source_number_set(source_text: str) -> set:
    """Backward-compatible view: the fragment-inclusive set."""
    return source_number_sets(source_text)[1]


def _figures_in(text: str) -> List[Tuple[str, str, bool]]:
    """(canon, snippet, currency_anchored) — the flag decides strictness:
    a currency-anchored figure must exist as a FULL source number; durations,
    percents and unit-free mentions stay lenient (fragment-tolerant)."""
    out: List[Tuple[str, str, bool]] = []
    for pat in _FACTUAL_PATTERNS:
        for m in re.finditer(pat, text or ""):
            canon = _canon_num(m.group("v"))
            if canon is None:
                continue
            snippet = re.sub(r"\s+", " ", text[max(0, m.start() - 30):m.end() + 20]).strip()
            currency = bool(re.search(r"(€|EUR|euros?)\s*$|^(?:€|EUR)\s*", m.group(0)))
            out.append((canon, snippet, currency))
    return out


def check_numbers(source_text: str, output: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Diff factual figures in the generated prose AND VISUAL SPECS against
    the source contract. Flag-only: returns warnings; the pipeline attaches
    them, nothing blocks.

    Prose fields use the unit-anchored patterns (amounts, percents,
    durations, years). Visual specs (waterfall bars, matrix cells, timeline
    labels, table data) are client-facing figures too — observed live
    (2026-08-30): a fully fabricated price waterfall (1 000 000 / 850 000…)
    on a template contract that contained ZERO amounts, invisible to the
    prose-only check. In specs: structural/geometry keys are skipped; small
    integers (<100) pass (indices, counts, short offsets like J+60);
    amount-like figures (>=100) and large digit runs in strings (J+180)
    must exist in the source."""
    src_full, src_all = source_number_sets(source_text)
    # Derived years: a timeline legitimately computes renewal horizons
    # (bail 9 ans from 2026 → 2029/2032/2035). Iteration 03 flagged four
    # CORRECT dates as invented. A pure year within [min source year,
    # max source year + 12] is a bounded derivation, not a fabrication —
    # applies to the VISUAL walker only; prose deadlines stay strict.
    _years = sorted({int(m.group(0)) for m in
                     re.finditer(r"(?<![\d.])(19|20)\d{2}(?![\d.])",
                                 source_text or "")})
    _year_min = _years[0] if _years else None
    _year_max = (_years[-1] + 12) if _years else None
    warnings: List[Dict[str, Any]] = []
    seen: set = set()

    def _flag(canon: Optional[str], context: str, strict: bool = False,
              year_window: bool = False) -> None:
        if canon is None or canon in seen:
            return
        # STRICT (currency amounts, standalone visual values): the number
        # must exist as a FULL source value — a digit-group fragment of a
        # larger amount must not rescue a mutated figure ("450 €" vs
        # "450 000 €", caught live by the P4a vision round).
        bank = src_full if strict else src_all
        if canon in bank:
            return
        # Derived years (VISUAL WALKER ONLY): renewal horizons computed from
        # a sourced year within the contract's horizon are legitimate
        # modeling; prose deadlines stay strict.
        if (year_window and canon.isdigit() and len(canon) == 4
                and _year_min is not None
                and _year_min <= int(canon) <= _year_max):
            return
        seen.add(canon)
        warnings.append({
            "value": canon,
            "context": re.sub(r"\s+", " ", str(context)).strip()[:120],
        })

    prose: List[str] = [str(output.get("summary", "") or "")]
    for sec in output.get("sections", []) or []:
        if isinstance(sec, dict):
            prose.append(str(sec.get("text", "") or ""))
            prose.extend(str(k) for k in (sec.get("key_points") or []))
            for claim in (sec.get("claims") or []):
                if isinstance(claim, dict):
                    prose.append(str(claim.get("text", "") or ""))
    for chip in output.get("risk_chips", []) or []:
        if isinstance(chip, dict):
            prose.append(str(chip.get("label", "") or ""))
            prose.append(str(chip.get("deadline", "") or ""))
    for chunk in prose:
        for canon, snippet, currency in _figures_in(chunk):
            _flag(canon, snippet, strict=currency)
            if len(warnings) >= 12:
                return warnings

    # ── Visual specs: the diagrams a client reads are figures too ────────
    _STRUCTURAL_KEYS = {
        "anchor", "priority", "x", "y", "w", "h", "width", "height", "cx",
        "cy", "r", "page", "index", "id", "level", "span", "col", "row",
        "size", "fontsize", "font_size", "status", "role", "type", "kind",
        "color", "colour",
    }

    def _walk_visual(node: Any, path: List[str]) -> None:
        if len(warnings) >= 12:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).lower() in _STRUCTURAL_KEYS:
                    continue
                _walk_visual(v, path + [str(k)])
        elif isinstance(node, list):
            for v in node:
                _walk_visual(v, path)
        elif isinstance(node, bool):
            return
        elif isinstance(node, (int, float)):
            # abs(): a -50000 adjustment is the sourced 50000 with a sign.
            # STRICT: a standalone bar/cell value is a client-facing figure —
            # a fragment of a larger source amount must not validate it.
            if abs(node) >= 100:
                raw = str(int(abs(node))) if float(node).is_integer() else str(abs(node))
                _flag(_canon_num(raw),
                      f"chiffre du visuel ({'/'.join(path[-2:])}): {node}",
                      strict=True)
        elif isinstance(node, str):
            where = "/".join(path[-2:]) or "visuel"
            # Whole numbers incl. thousand separators — a fragment match of
            # "000" inside "24 000" canon'd to "0" produced phantom warnings
            # (P4a bail_02). The trailing (?:...) alternative keeps plain
            # integers (J+180) and decimals (99,5) working.
            _VIS_NUM_RE = (r"\d{1,3}(?:[\s\u00A0\u202F.]\d{3})+(?:[.,]\d+)?"
                           r"|\d+(?:[.,]\d+)?")
            # Date-aware masking (iteration 03): an ISO/French date
            # "2026-03-01" decomposed into fragments ("03" → canon "3")
            # that matched nothing in the source. Dates are one token: mask
            # them out, then apply the derived-YEAR window to their year.
            _DATE_RE = (r"(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
                        r"|\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d{2}")
            for dm in re.finditer(_DATE_RE, node):
                y = re.search(r"(?:19|20)\d{2}", dm.group(0)).group(0)
                _flag(_canon_num(y),
                      f"année du visuel ({where}): « {node[:60]} »",
                      year_window=True)
            masked = re.sub(_DATE_RE, "\u2588", node)
            for m in re.finditer(_VIS_NUM_RE, masked):
                _flag(_canon_num(m.group(0)),
                      f"chiffre du visuel ({where}): « {node[:60]} »",
                      year_window=True)
            for canon, _snip, _cur in _figures_in(masked):
                _flag(canon, f"chiffre du visuel ({where}): « {node[:60]} »",
                      strict=_cur, year_window=True)

    for v in output.get("visuals") or []:
        if isinstance(v, dict):
            _walk_visual(v.get("spec"), [str(v.get("type", "visual"))])
    return warnings[:12]


# ── 5. Output-language validation ────────────────────────────────────────
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def validate_output_language(text: str, expected: str) -> Tuple[bool, Optional[str]]:
    """Deterministic output-language check: no CJK anywhere, and the pipeline's
    stopword detector agrees with the expected language on a long sample."""
    if _CJK_RE.search(text or ""):
        return False, "caractères chinois/japonais/coréens détectés dans la sortie"
    det = _quick_lang(text or "")
    if expected and det and det != expected:
        return False, f"langue de sortie '{det}' != langue attendue '{expected}'"
    return True, None


def _quick_lang(text: str) -> Optional[str]:
    try:
        from phase1_pipeline import detect_language
        return detect_language((text or "")[:4000])
    except Exception:
        return None