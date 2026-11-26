"""Two-stage deterministic + optional NLI verification for ContractIR v2.

Stage 1 (zero LLM calls):
  1A. Verbatim quote containment inside the exact referenced `clause_id`
      (distinguishing `wrong_clause` vs `quote_not_found`).
  1B. Deterministic numeric, currency, day/commission qualifier, silence
      polarity, and foreign-party role leak guards.
  1C. Fedlex SQLite statute firewall (official_url, version_date, genuine text).
  1D. Document SHA-256 + template placeholder detection (`draft_template`).

Stage 2 (optional `entailment_fn` hook):
  Runs contextual entailment verification on surviving claims.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from v2.corpus import SwissCorpusDB, short_label
from v2.ingest import count_placeholders, parse_contract_clauses
from v2.schema import ContractIR, Evidence, VerificationState

EntailmentFn = Callable[[str, str], Tuple[bool, str]]

_SPELLED_NUMS = {
    "un": "1",
    "une": "1",
    "deux": "2",
    "trois": "3",
    "quatre": "4",
    "cinq": "5",
    "six": "6",
    "sept": "7",
    "huit": "8",
    "neuf": "9",
    "dix": "10",
    "douze": "12",
    "quinze": "15",
    "vingt": "20",
    "vingt-quatre": "24",
    "vingt quatre": "24",
    "trente": "30",
    "quarante": "40",
    "cinquante": "50",
    "soixante": "60",
    "quatre-vingt": "80",
    "quatre-vingts": "80",
    "cent": "100",
}

_DAY_EXPR_RE = re.compile(
    r"\b(\d+|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|douze|quinze|"
    r"vingt(?:[-\s]quatre)?|trente|quarante|cinquante|soixante|quatre-vingts?|cent)\s+jours?"
    r"(?:\s+(ouvres?|ouvrables?|calendaires?))?\b"
)

_CANONICAL_PARTY_ROLES: Tuple[str, ...] = (
    "mandant",
    "mandataire",
    "prestataire",
    "client",
    "fournisseur",
    "bailleur",
    "locataire",
    "preneur",
    "editeur",
    "licencie",
    "employeur",
    "salarie",
    "travailleur",
    "cedant",
    "cessionnaire",
    "vendeur",
    "acheteur",
)

_STOPWORDS = frozenset(
    {
        "dans",
        "pour",
        "avec",
        "sans",
        "sous",
        "entre",
        "toute",
        "tout",
        "tous",
        "cette",
        "sont",
        "etre",
        "avoir",
        "peut",
        "doit",
        "selon",
        "mais",
        "elle",
        "leur",
        "leurs",
        "ainsi",
        "article",
        "contrat",
        "partie",
        "parties",
    }
)


@dataclass(frozen=True)
class VerificationIssue:
    kind: str
    item_type: str
    item_label: str
    clause_id: str
    detail: str


def _fold(s: str) -> str:
    s = (
        str(s or "")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2011", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    s = "".join(
        c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", s).strip()


def _norm_for_match(s: str) -> str:
    s = _fold(s)
    # Collapse thousand separators (' or space between digits) for Swiss/FR numbers
    s = re.sub(r"(?<=\d)['\s](?=\d{3}\b)", "", s)
    s = s.replace(".-", "")
    return s.strip(" .,;:!?«»\"'")


def _extract_numbers(text: str) -> Set[str]:
    norm = _norm_for_match(text)
    norm = re.sub(r"(?<=\d),(?=\d)", ".", norm)
    nums: Set[str] = set()
    for raw in re.findall(r"\b\d+(?:\.\d+)?\b", norm):
        if "." in raw:
            cleaned = raw.rstrip("0").rstrip(".")
        else:
            cleaned = raw.lstrip("0") or "0"
        nums.add(cleaned)
    for word, val in _SPELLED_NUMS.items():
        if word in ("un", "une"):
            if re.search(rf"\b{word}\s+(?:an|mois|jour|heure|semaine)", norm):
                nums.add(val)
        elif re.search(rf"\b{re.escape(word)}\b", norm):
            nums.add(val)
    return nums


def _extract_currencies(text: str) -> Set[str]:
    raw = str(text or "")
    folded = _fold(raw)
    found: Set[str] = set()
    if re.search(r"\bchf\b|\bfr\.?\b|francs?\s+suisses?", folded):
        found.add("CHF")
    if "€" in raw or re.search(r"\beur\b|\beuros?\b", folded):
        found.add("EUR")
    if "$" in raw or re.search(r"\busd\b|\bdollars?\b", folded):
        found.add("USD")
    if "£" in raw or re.search(r"\bgbp\b|\blivres?\s+sterling\b", folded):
        found.add("GBP")
    return found


def _norm_day_qual(q: str) -> str:
    q = _fold(q)
    if q.startswith("ouvre") and not q.startswith("ouvrable"):
        return "ouvres"
    if q.startswith("ouvrable"):
        return "ouvrables"
    if q.startswith("calendaire"):
        return "calendaires"
    return q


def _extract_day_exprs(text: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for num_raw, qual_raw in _DAY_EXPR_RE.findall(_fold(text)):
        num = _SPELLED_NUMS.get(num_raw, num_raw)
        qual = _norm_day_qual(qual_raw) if qual_raw else ""
        out.append((num, qual))
    return out


def _check_day_qualifiers(
    claim_text: str, source_text: str, fallback_contract_text: str = ""
) -> Optional[str]:
    claim_exprs = _extract_day_exprs(claim_text)
    if not claim_exprs:
        return None

    src_exprs = _extract_day_exprs(source_text)
    all_exprs = _extract_day_exprs(f"{source_text} {fallback_contract_text}")
    if not all_exprs:
        return None

    # Build map of day_count -> set of qualifiers seen in the local source (then full contract)
    src_by_num: Dict[str, Set[str]] = {}
    for n, q in src_exprs:
        if q:
            src_by_num.setdefault(n, set()).add(q)
    all_by_num: Dict[str, Set[str]] = {}
    for n, q in all_exprs:
        if q:
            all_by_num.setdefault(n, set()).add(q)

    # Also check unqualified single-source fallback (e.g. claim has different count typo)
    src_all_quals = {q for _, q in src_exprs if q}

    for num, c_qual in claim_exprs:
        expected = src_by_num.get(num) or all_by_num.get(num) or (src_all_quals if len(src_all_quals) == 1 and not fallback_contract_text else set())
        if not expected:
            continue
        if not c_qual:
            return f"day_qualifier_dropped (expected {', '.join(sorted(expected))} for {num} jours)"
        if c_qual not in expected:
            return f"day_qualifier_mismatch ({c_qual} vs {', '.join(sorted(expected))} for {num} jours)"
    return None


def _check_commission_qualifier(claim_text: str, source_text: str) -> Optional[str]:
    src_fold = _fold(source_text)
    claim_fold = _fold(claim_text)
    if "effectivement encaiss" in src_fold:
        if any(w in claim_fold for w in ("commission", "remuneration", "pourcentage", "%")):
            if not any(w in claim_fold for w in ("encaiss", "percu", "recu")):
                return "commission_qualifier_dropped (effectivement encaisse)"
    return None


def _check_silence_polarity(
    silence_rule: str, if_true: str, if_false: str, source_text: str
) -> Optional[str]:
    src_fold = _fold(source_text)
    rule_fold = _fold(silence_rule)
    combined_fold = _fold(f"{silence_rule} {if_true} {if_false}")

    src_negates_silence = bool(
        re.search(
            r"(?:silence|absence de reponse|defaut de reponse)\s+ne\s+vaut\s+pas\s+acceptation"
            r"|silence\s+vaut\s+(?:refus|rejet)",
            src_fold,
        )
    )
    src_affirms_silence = bool(
        re.search(
            r"(?:silence|absence de reponse|defaut de reponse)\s+vaut\s+acceptation",
            src_fold,
        )
    ) and not src_negates_silence

    if src_negates_silence:
        # Check if silence_rule (or branch mentioning silence) flips to affirmative acceptance
        target = rule_fold if rule_fold else combined_fold
        if "acceptation" in target:
            has_neg = bool(
                re.search(
                    r"\bne\s+vaut\s+pas\b|\bpas\b|\bnon\b|\baucun(?:e)?\b|"
                    r"\brefus\b|\brejet\b|\bexclut\b|≠",
                    target,
                )
            )
            if re.search(r"vaut\s+acceptation|acceptation\s+tacite", target) and not has_neg:
                return "silence_polarity_inversion (source negates silence acceptance)"

    if src_affirms_silence and rule_fold:
        if re.search(r"ne\s+vaut\s+pas\s+acceptation|vaut\s+(?:refus|rejet)", rule_fold):
            return "silence_polarity_inversion (source affirms silence acceptance)"
    return None


def _check_foreign_party_role(actor: str, contract_roles_fold: str) -> Optional[str]:
    actor_fold = _fold(actor)
    if not actor_fold or not contract_roles_fold:
        return None
    for role in _CANONICAL_PARTY_ROLES:
        if re.search(rf"\b{role}s?\b", actor_fold):
            if not re.search(rf"\b{role}s?\b", contract_roles_fold):
                return f"foreign_party_role ({role!r} not present in contract)"
    return None


def _word_overlap_ratio(quote: str, target: str) -> float:
    q_words = {
        w for w in re.findall(r"[a-z]{4,}", _fold(quote)) if w not in _STOPWORDS
    }
    if not q_words:
        return 1.0
    t_words = set(re.findall(r"[a-z]{4,}", _fold(target)))
    return len(q_words & t_words) / len(q_words)


def _best_statute_excerpt(text: str, heading: str = "") -> str:
    for ln in (text or "").splitlines():
        s = ln.strip()
        if len(s) >= 20:
            return s[:240]
    return (heading or text or "").strip()[:240]


def verify_ir_report(
    ir: ContractIR,
    contract_text: Optional[str] = None,
    db: Optional[SwissCorpusDB] = None,
    entailment_fn: Optional[EntailmentFn] = None,
) -> Tuple[ContractIR, List[VerificationIssue]]:
    """Verify all contract claims & statutes in a ContractIR and return (ir, issues)."""
    text_str = str(contract_text or "")
    issues: List[VerificationIssue] = []

    if text_str and not ir.clauses:
        ir.clauses = parse_contract_clauses(text_str)
    if text_str:
        ir.audit.document_sha256 = hashlib.sha256(text_str.encode("utf-8")).hexdigest()[:16]
        ph = count_placeholders(text_str)
        ir.template_placeholders = ph
        ir.audit.template_placeholders = ph
        if ph > 0 and ir.status != "lawyer_approved":
            ir.status = "draft_template"

    clause_by_id = {c.id: c for c in ir.clauses}
    clause_norm = {cid: _norm_for_match(c.text) for cid, c in clause_by_id.items()}
    clause_raw = {cid: c.text for cid, c in clause_by_id.items()}
    all_clauses_norm = " ".join(clause_norm.values())
    full_norm = _norm_for_match(text_str) if text_str else all_clauses_norm

    # Source text used for foreign-role detection (prefer real clause texts; fallback contract_text)
    contract_source_fold = _fold(
        " ".join([f"{c.title} {c.text}" for c in ir.clauses]) + " " + text_str
    )

    def _verify_quote(
        item_type: str, item_label: str, clause_id: str, quote: str
    ) -> Tuple[bool, str, str]:
        """Returns (ok, reason_kind, matched_source_text)."""
        q_strip = (quote or "").strip()
        if len(q_strip) < 4:
            return False, "quote_missing", ""
        qn = _norm_for_match(q_strip)
        if not qn:
            return False, "quote_missing", ""

        cid = (clause_id or "").strip()
        if cid and cid in clause_norm:
            target_norm = clause_norm[cid]
            target_raw = clause_raw[cid]
            if qn in target_norm:
                return True, "", target_raw
            # Diagnose wrong clause vs completely absent quote
            for other_id, other_norm in clause_norm.items():
                if other_id != cid and qn in other_norm:
                    return False, f"wrong_clause (quote found in {other_id}, not {cid})", ""
            return False, f"quote_not_found_in_{cid}", ""

        if qn in all_clauses_norm or qn in full_norm:
            return True, "", text_str or all_clauses_norm
        return False, "quote_not_found", ""

    verified_c = 0
    unbound_c = 0

    def _fail(item_type: str, label: str, clause_id: str, kind: str, detail: str) -> VerificationState:
        nonlocal unbound_c
        unbound_c += 1
        issues.append(
            VerificationIssue(
                kind=kind,
                item_type=item_type,
                item_label=label,
                clause_id=clause_id,
                detail=detail,
            )
        )
        return "unbound"

    def _succeed() -> VerificationState:
        nonlocal verified_c
        verified_c += 1
        return "verified_contract"

    # --- MoneyTerm checks ---
    for m in ir.money_terms:
        ok, err_kind, src_raw = _verify_quote("MoneyTerm", m.label, m.clause_id, m.quote)
        if not ok:
            m.state = _fail("MoneyTerm", m.label, m.clause_id, err_kind.split()[0], err_kind)
            continue

        src_money_str = f"{m.quote} {src_raw}"

        # Currency parity
        c_curr = _extract_currencies(f"{m.amount_display} {m.currency}")
        s_curr = _extract_currencies(src_money_str)
        if c_curr and s_curr and not c_curr.issubset(s_curr):
            m.state = _fail(
                "MoneyTerm",
                m.label,
                m.clause_id,
                "currency_mismatch",
                f"{sorted(c_curr)} vs source {sorted(s_curr)}",
            )
            continue
        if c_curr and not s_curr:
            m.state = _fail(
                "MoneyTerm",
                m.label,
                m.clause_id,
                "currency_invented",
                f"currency {sorted(c_curr)} absent from clause",
            )
            continue

        # Numeric parity on primary amount_display
        c_nums = _extract_numbers(m.amount_display)
        s_nums = _extract_numbers(src_money_str)
        if c_nums and not c_nums.issubset(s_nums):
            m.state = _fail(
                "MoneyTerm",
                m.label,
                m.clause_id,
                "number_mismatch",
                f"{sorted(c_nums - s_nums)} not in source {sorted(s_nums)}",
            )
            continue

        # Commission qualifier preservation
        comm_err = _check_commission_qualifier(f"{m.label} {m.note}", src_raw or m.quote)
        if comm_err:
            m.state = _fail("MoneyTerm", m.label, m.clause_id, "qualifier", comm_err)
            continue

        # Optional Stage-2 NLI entailment
        if entailment_fn is not None:
            claim_desc = f"{m.label}: {m.amount_display} ({m.tax_basis}) {m.note}".strip()
            ok_nli, reason_nli = entailment_fn(claim_desc, m.quote or src_raw)
            if not ok_nli:
                msg = f"Stage 2 NLI ({m.label}): {reason_nli}"
                if msg not in ir.unresolved_notes:
                    ir.unresolved_notes.append(msg)
                m.state = _fail("MoneyTerm", m.label, m.clause_id, "entailment", reason_nli)
                continue

        m.state = _succeed()

    # --- TimeTerm checks ---
    for t in ir.time_terms:
        if not t.resolved:
            t.state = "unresolved"
            continue
        ok, err_kind, src_raw = _verify_quote("TimeTerm", t.label, t.clause_id, t.quote)
        if not ok:
            t.state = _fail("TimeTerm", t.label, t.clause_id, err_kind.split()[0], err_kind)
            continue

        claim_time_str = f"{t.label} {t.value_display} {t.note}"
        c_nums = _extract_numbers(t.value_display)
        s_nums = _extract_numbers(f"{t.quote} {src_raw}")
        if c_nums and not c_nums.issubset(s_nums):
            t.state = _fail(
                "TimeTerm",
                t.label,
                t.clause_id,
                "number_mismatch",
                f"{sorted(c_nums - s_nums)} not in source",
            )
            continue

        day_err = _check_day_qualifiers(claim_time_str, f"{t.quote} {src_raw}")
        if day_err:
            t.state = _fail("TimeTerm", t.label, t.clause_id, "day_qualifier", day_err)
            continue

        if entailment_fn is not None:
            claim_desc = f"{t.label}: {t.value_display} ({t.trigger_event}) {t.note}".strip()
            ok_nli, reason_nli = entailment_fn(claim_desc, t.quote or src_raw)
            if not ok_nli:
                msg = f"Stage 2 NLI ({t.label}): {reason_nli}"
                if msg not in ir.unresolved_notes:
                    ir.unresolved_notes.append(msg)
                t.state = _fail("TimeTerm", t.label, t.clause_id, "entailment", reason_nli)
                continue

        t.state = _succeed()

    # --- DecisionGate checks ---
    for g in ir.decision_gates:
        ok, err_kind, src_raw = _verify_quote("DecisionGate", g.title, g.clause_id, g.quote)
        if not ok:
            g.state = _fail("DecisionGate", g.title, g.clause_id, err_kind.split()[0], err_kind)
            continue

        pol_err = _check_silence_polarity(
            g.silence_rule, g.if_true, g.if_false, f"{g.quote} {src_raw}"
        )
        if pol_err:
            g.state = _fail("DecisionGate", g.title, g.clause_id, "silence_polarity", pol_err)
            continue

        day_err = _check_day_qualifiers(
            f"{g.question} {g.if_true} {g.if_false} {g.exception}",
            f"{g.quote} {src_raw}",
            fallback_contract_text=contract_source_fold,
        )
        if day_err:
            g.state = _fail("DecisionGate", g.title, g.clause_id, "day_qualifier", day_err)
            continue

        if entailment_fn is not None:
            claim_desc = (
                f"{g.title} | Si oui: {g.if_true} | Si non: {g.if_false} | Silence: {g.silence_rule}"
            )
            ok_nli, reason_nli = entailment_fn(claim_desc, g.quote or src_raw)
            if not ok_nli:
                msg = f"Stage 2 NLI ({g.title}): {reason_nli}"
                if msg not in ir.unresolved_notes:
                    ir.unresolved_notes.append(msg)
                g.state = _fail("DecisionGate", g.title, g.clause_id, "entailment", reason_nli)
                continue

        g.state = _succeed()

    # --- Obligation checks ---
    for o in ir.obligations:
        ok, err_kind, src_raw = _verify_quote("Obligation", o.topic, o.clause_id, o.quote)
        if not ok:
            o.state = _fail("Obligation", o.topic, o.clause_id, err_kind.split()[0], err_kind)
            continue

        role_err = _check_foreign_party_role(o.actor, contract_source_fold)
        if role_err:
            o.state = _fail("Obligation", o.topic, o.clause_id, "foreign_party_role", role_err)
            continue

        ob_claim_str = f"{o.topic} {o.action} {o.deadline} {o.remedy_on_breach}"
        src_ob_str = f"{o.quote} {src_raw}"

        day_err = _check_day_qualifiers(ob_claim_str, src_ob_str)
        if day_err:
            o.state = _fail("Obligation", o.topic, o.clause_id, "day_qualifier", day_err)
            continue

        comm_err = _check_commission_qualifier(ob_claim_str, src_ob_str)
        if comm_err:
            o.state = _fail("Obligation", o.topic, o.clause_id, "qualifier", comm_err)
            continue

        if entailment_fn is not None:
            claim_desc = f"{o.actor} — {o.topic}: {o.action} (échéance: {o.deadline})".strip()
            ok_nli, reason_nli = entailment_fn(claim_desc, o.quote or src_raw)
            if not ok_nli:
                msg = f"Stage 2 NLI ({o.topic}): {reason_nli}"
                if msg not in ir.unresolved_notes:
                    ir.unresolved_notes.append(msg)
                o.state = _fail("Obligation", o.topic, o.clause_id, "entailment", reason_nli)
                continue

        o.state = _succeed()

    # --- Stage 1C: Statute firewall (Fedlex SQLite) ---
    is_contract_only = (ir.jurisdiction or "").upper() == "CONTRACT_ONLY"
    include_french = (ir.jurisdiction or "").upper() in ("FR", "ALL")
    corpus_db = db or SwissCorpusDB(include_french=include_french)

    def _all_statute_refs() -> Iterable[Evidence]:
        for ev in ir.statutes:
            yield ev
        for sec in ir.sections:
            for ev in sec.statutes:
                yield ev
        for o in ir.obligations:
            for ev in o.statutes:
                yield ev

    for ev in _all_statute_refs():
        if ev.kind != "statute":
            continue
        if is_contract_only:
            ev.state = "cited_unverified"
            ev.official_url = ""
            ev.version_date = ""
            issues.append(
                VerificationIssue(
                    kind="contract_only_statute",
                    item_type="Evidence",
                    item_label=ev.label,
                    clause_id=ev.clause_id,
                    detail="External statute disabled in CONTRACT_ONLY mode.",
                )
            )
            continue

        row = corpus_db.get_article(ev.code, ev.article)
        if not row:
            ev.state = "cited_unverified"
            issues.append(
                VerificationIssue(
                    kind="statute_not_found",
                    item_type="Evidence",
                    item_label=ev.label or f"{ev.code} art. {ev.article}",
                    clause_id=ev.clause_id,
                    detail="Article absent du corpus officiel chargé.",
                )
            )
            continue

        ev.code = row["code"]
        ev.article = row["article"]
        ev.label = short_label(row["code"], row["article"])
        ev.official_url = row["official_url"]
        ev.version_date = row["version_date"]

        combined_official = f"{row.get('heading', '')}\n{row.get('text', '')}"
        if not ev.quote:
            ev.quote = _best_statute_excerpt(row["text"], row.get("heading", ""))
        else:
            qn = _norm_for_match(ev.quote)
            tn = _norm_for_match(combined_official)
            if qn not in tn and _word_overlap_ratio(ev.quote, combined_official) < 0.45:
                # Replace mismatched statute quote with verified official text excerpt
                issues.append(
                    VerificationIssue(
                        kind="statute_quote_replaced",
                        item_type="Evidence",
                        item_label=ev.label,
                        clause_id=ev.clause_id,
                        detail="Extrait légal remplacé par le texte officiel Fedlex.",
                    )
                )
                ev.quote = _best_statute_excerpt(row["text"], row.get("heading", ""))
        ev.state = "verified_statute"

    ir.audit.verified_contract_claims = verified_c
    ir.audit.unbound_claims = unbound_c
    ir.audit.verified_statutes = len(
        {(s.code, s.article) for s in ir.statutes if s.state == "verified_statute"}
    )
    return ir, issues


def verify_ir(
    ir: ContractIR,
    contract_text: Optional[str] = None,
    db: Optional[SwissCorpusDB] = None,
    entailment_fn: Optional[EntailmentFn] = None,
) -> ContractIR:
    """Deterministically verify all quotes & statutes in a ContractIR."""
    verified_ir, _ = verify_ir_report(
        ir, contract_text=contract_text, db=db, entailment_fn=entailment_fn
    )
    return verified_ir
