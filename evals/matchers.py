"""
Shared matching helpers for the v2 golden-dataset eval harness.

Single source of truth used by:
  - scripts/build_eval_corpus.py  (ground-truth self-verification),
  - scripts/run_eval_corpus.py    (iteration metrics),
  - evals/test_pipeline.py        (pytest gates).

Two matching problems live here:
  1. CHIP matching — the LLM legitimately paraphrases legal concepts, so an
     expected chip is satisfied by a substring, key-token overlap, or any of
     a curated synonym surface form (FR + EN).
  2. VALUE matching — figures must match with digit boundaries and must not
     count inside article references ("Article 10" is not the value 10) or
     postal codes ("75009" is not 750). Textual variants match on
     whitespace-normalized lowercase substring.
"""
import re

# ── Text normalization ───────────────────────────────────────────────────────

_THIN = {"\u00a0": " ", "\u202f": " ", "\u2009": " "}


def norm(text: str) -> str:
    """Lowercase, unify exotic spaces, collapse whitespace."""
    t = (text or "").lower()
    for k, v in _THIN.items():
        t = t.replace(k, v)
    return re.sub(r"\s+", " ", t).strip()


# ── Value (figure / claim-variant) matching ──────────────────────────────────

_NUM_RE = re.compile(r"^[\d\s\u00a0\u202f.,]+$")
# A law-reference context: the token immediately before the number is a
# standalone "Article"/"art."/"L."/"R."/"n°" — word-boundary anchored so
# the trailing letters of words like "EUR" or "Lyon" never match.
_ART_CTX = re.compile(r"\b(?:art(?:icle)?|[lLrR]|n°)\.?\s*$", re.IGNORECASE)


def _canon_num(raw: str) -> str:
    """'450 000' → '450000' ; '450,000' → '450000' ; '99,5' → '99.5'.

    A separator followed by a full group of 3 digits (once or chained) is a
    THOUSANDS separator (FR space/dot, EN comma); otherwise a decimal point.
    """
    s = (raw or "").strip()
    for k in _THIN:
        s = s.replace(k, "")
    s = s.replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)
    s = s.replace(",", ".")
    return s


def _digits_only(v: str) -> bool:
    return bool(_NUM_RE.match(v.strip())) and any(c.isdigit() for c in v)


def value_present(text: str, variant: str) -> bool:
    """Does this variant occur in text?

    Numeric variants: boundary-aware digit match (so '750' does not hit
    '75009'), tolerant of FR/EN thousand separators ('450 000' == '450,000'
    == '450.000'), ignoring occurrences that are article/law references
    ('Article 10' is not the value 10).
    Textual variants: substring on normalized text.
    """
    v = (variant or "").strip()
    if not v:
        return False
    if _digits_only(v):
        canon = _canon_num(v)
        sep = r"[\s\u00a0\u202f.,]"
        parts = canon.split(".")
        int_part = parts[0]
        rev = int_part[::-1]
        chunks = [rev[i:i + 3][::-1] for i in range(0, len(rev), 3)]
        groups = chunks[::-1]
        num_pat = sep.join(re.escape(g) for g in groups)
        if len(parts) == 2 and parts[1]:
            num_pat += r"[.,]" + re.escape(parts[1])
        pat = rf"(?<!\d){num_pat}(?!\d)"
        for m in re.finditer(pat, text or ""):
            before = (text or "")[max(0, m.start() - 14):m.start()]
            if _ART_CTX.search(before):
                continue  # an article reference, not a value
            return True
        return False
    return norm(v) in norm(text)


def claim_hit(output_text: str, fact: dict) -> bool:
    """At least one surface variant of a labeled fact appears in output."""
    return any(value_present(output_text, v) for v in fact.get("any", []))


def forbidden_violations(output_text: str, forbidden) -> list:
    """Variants of forbidden facts/hallucinations that DO appear."""
    hits = []
    for f in forbidden or []:
        for v in f.get("any", [f]) if isinstance(f, dict) else [f]:
            if value_present(output_text, v):
                hits.append(f.get("desc", v) if isinstance(f, dict) else v)
                break
    return hits


# ── Risk-chip matching (semantic surface forms, FR + EN) ────────────────────

CHIP_SYNONYMS = {
    # ── from the original harness (6-case dataset compat) ──
    "prix": {"prix", "montant", "earn-out", "earnout", "indemnité", "indemnite",
             "contrepartie", "rémunération", "remuneration", "paiement",
             "versement", "price", "purchase price", "consideration", "fee"},
    "propriété intellectuelle": {"propriété intellectuelle", "propriete intellectuelle",
                                 "pi", "droits de propriété", "droits de propriete",
                                 "droits intellectuels", "copyright", "brevet", "marque",
                                 "licence", "intellectual property", "ip"},
    "confidentialité": {"confidentialité", "confidentialite", "non-divulgation",
                        "non divulgation", "secret", "ndas", "confidentiality", "nda"},
    "non-divulgation": {"non-divulgation", "non divulgation", "confidentialité",
                        "confidentialite", "secret", "confidentiality"},
    "indemnité": {"indemnité", "indemnite", "pénalité", "penalite", "dommages",
                  "garantie", "compensation", "clause pénale", "clause penale",
                  "penalty", "liquidated damages", "damages"},
    "droit applicable": {"droit applicable", "loi applicable", "juridiction",
                         "tribunal", "compétence", "competence", "arbitrage",
                         "governing law", "jurisdiction", "applicable law"},
    "résiliation": {"résiliation", "resiliation", "résolution", "resolution",
                    "annulation", "caducité", "caducite", "terminaison", "rupture",
                    "termination", "rescission"},
    "responsabilité limitée": {"responsabilité limitée", "responsabilite limitee",
                               "responsabilité plafonnée", "responsabilite plafonnee",
                               "plafond de responsabilité", "plafond de responsabilite",
                               "cap de responsabilité", "cap de responsabilite",
                               "limitation de responsabilité", "limitation de responsabilite",
                               "liability cap", "limited liability"},
    "données personnelles": {"données personnelles", "donnees personnelles", "rgpd",
                             "gdpr", "protection des données", "protection des donnees",
                             "données", "donnees", "personal data", "data protection"},
    "abonnement": {"abonnement", "souscription", "subscription", "tarif",
                   "frais récurrents", "frais recurrents", "redevance",
                   "redevances", "monthly fee"},
    "dépôt de garantie": {"dépôt de garantie", "depot de garantie", "caution",
                          "garantie locative", "dépôt", "depot", "security deposit",
                          "deposit"},
    "cession": {"cession", "transfert", "transmission", "sous-location",
                "sous location", "transfer", "assignment"},
    "loyer": {"loyer", "loyers", "indice", "révision", "revision", "charges",
              "rent"},
    "garantie": {"garantie", "garanties", "warranty", "caution", "guarantee",
                 "warranties"},
    "non-concurrence": {"non-concurrence", "non concurrence", "non-compete",
                        "non compete", "noncompete"},
    "conditions suspensives": {"conditions suspensives", "condition suspensive",
                               "conditions préalables", "conditions prealables",
                               "suspensif", "conditions precedent",
                               "suspensive conditions", "cp"},
    "earn-out": {"earn-out", "earnout", "earn out", "complément de prix",
                 "complement de prix", "prix variable", "earn-out"},
    "honoraires": {"honoraires", "frais", "rémunération", "remuneration", "tarif",
                   "indices syntec", "syntec", "fees"},
    "syntec": {"syntec", "indices syntec", "indice syntec",
               "révision des honoraires", "revision des honoraires",
               "révision honoraires", "honoraires révisés", "honoraires"},
    # ── v2 additions ──
    "séquestre": {"séquestre", "sequestre", "escrow", "compte séquestre",
                  "consignation", "bloqué", "bloque"},
    "escrow": {"escrow", "séquestre", "sequestre"},
    "clause résolutoire": {"clause résolutoire", "clause resolutoire", "résolutoire",
                           "resolutoire", "résiliation", "resiliation", "résolution",
                           "resolution", "forclusion"},
    "clause pénale": {"clause pénale", "clause penale", "pénalité", "penalite",
                      "indemnité forfaitaire", "indemnite forfaitaire",
                      "liquidated damages", "penalty"},
    "révision": {"révision", "revision", "indexation", "indice", "ilc", "irl",
                 "indice des loyers commerciaux", "révision triennale",
                 "revision triennale", "révision du loyer", "revision du loyer",
                 "loyer révisé", "review"},
    "destination": {"destination", "activité", "activite", "activités",
                    "activites", "usage autorisé", "usage autorise"},
    "travaux": {"travaux", "aménagement", "amenagement", "aménagements",
                "amenagements", "remise en état", "remise en etat"},
    "agrément": {"agrément", "agrement", "approbation", "consentement",
                 "accord des associés", "accord des associes", "accord préalable",
                 "accord prealable", "agrément des associés"},
    "exclusivité": {"exclusivité", "exclusivite", "exclusive", "exclusif",
                    "exclusivity", "exclusive distribution"},
    "préavis": {"préavis", "preavis", "pré-avis", "pre-avis", "délai de préavis",
                "delai de preavis", "congé", "conge", "notice", "notice period"},
    "objectifs": {"objectifs", "objectif", "minimums", "minima", "objectifs annuels",
                  "chiffre d'affaires minimum", "ca minimum", "ca annuel minimum",
                  "targets", "annual target"},
    "sla": {"sla", "niveau de service", "disponibilité", "disponibilite",
            "taux de disponibilité", "taux de disponibilite", "service level",
            "availability"},
    "cautionnement": {"caution", "cautionnement", "caution solidaire",
                      "engagement de caution", "garant personnel", "sureté",
                      "surete", "personal guarantee", "guarantee"},
    "prêt": {"prêt", "pret", "emprunt", "remboursement", "crédit", "credit",
             "loan", "borrowing"},
    "salaire": {"salaire", "salaires", "rémunération", "remuneration", "paie",
                "brut annuel", "rémunération brute", "remuneration brute",
                "salary", "compensation"},
    "période d'essai": {"période d'essai", "periode d'essai", "periode essai",
                        "essai", "probation", "probation period"},
    "mobilité": {"mobilité", "mobilite", "clause de mobilité", "clause de mobilite",
                 "mutation", "geographic mobility"},
    "charges": {"charges", "provisions", "provision sur charges", "charges locatives",
                "charges récupérables", "charges recuperables"},
    "assurance": {"assurance", "risques locatifs", "police d'assurance",
                  "assurance obligatoire", "insurance"},
    "état des lieux": {"état des lieux", "etat des lieux", "inventaire",
                       "condition report", "inventory"},
    "personnel": {"personnel", "salariés", "salaries", "transfert du personnel",
                  "transfert de personnel", "reprise du personnel", "employees",
                  "staff", "employee transfer"},
    "durée": {"durée", "duree", "prolongation", "engagement", "term",
              "duration", "renewal"},
}

_TOKEN_SPLIT = re.compile(r"[\s\-/€.,;:()«»\"']+")


def chip_matches(expected: str, generated_labels) -> bool:
    """Expected chip satisfied by any generated chip label: substring,
    key-token overlap, or synonym surface form (FR + EN)."""
    exp_l = (expected or "").lower().strip()
    gen = [str(g or "").lower().strip() for g in generated_labels or []]
    if not gen:
        return False
    all_tokens = set()
    for g in gen:
        for tok in _TOKEN_SPLIT.split(g):
            if len(tok) > 3:
                all_tokens.add(tok)
    exp_tokens = {t for t in _TOKEN_SPLIT.split(exp_l) if len(t) > 3}
    syn_forms = CHIP_SYNONYMS.get(exp_l, {exp_l})
    return (
        any(exp_l in g or g in exp_l for g in gen)
        or (exp_tokens and exp_tokens.issubset(all_tokens))
        or any(any(sf in g for sf in syn_forms) for g in gen)
    )


def chips_missing(expected_chips, generated_labels) -> list:
    return [c for c in expected_chips or [] if not chip_matches(c, generated_labels)]


# ── Aggregate output text for claim/figure matching ─────────────────────────

def output_prose(result: dict) -> str:
    """Concatenate every prose surface where a labeled fact may legitimately
    appear: summary, sections (text, key_points, claims), chip labels and
    deadlines, visual titles/why-labels."""
    parts = [str(result.get("summary", "") or ""),
             str(result.get("title", "") or ""),
             str(result.get("subtitle", "") or "")]
    for sec in result.get("sections", []) or []:
        if isinstance(sec, dict):
            parts.append(str(sec.get("title", "") or ""))
            parts.append(str(sec.get("text", "") or ""))
            parts.extend(str(k) for k in (sec.get("key_points") or []))
            for claim in (sec.get("claims") or []):
                if isinstance(claim, dict):
                    parts.append(str(claim.get("text", "") or ""))
    for chip in result.get("risk_chips", []) or []:
        if isinstance(chip, dict):
            parts.append(str(chip.get("label", "") or ""))
            parts.append(str(chip.get("deadline", "") or ""))
            parts.append(str(chip.get("basis", "") or ""))
    for v in result.get("visuals") or []:
        if isinstance(v, dict):
            parts.append(str(v.get("why", "") or ""))
    return "\n".join(p for p in parts if p)