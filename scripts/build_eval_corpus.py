"""
P4a — Evaluation corpus builder (v2 golden dataset).

Deterministic generator of labeled French contract cases: families × states ×
pathologies, each shipping FREE ground truth because the generator knows what
it placed (amounts, dates, clauses, governing articles).

Why deterministic (no LLM in the generator):
  - anti-self-grading is inherent: the pipeline's model (gpt-oss:20b) never
    authored its own eval inputs — stronger than cross-model generation;
  - labels are exact, not LLM-asserted: figures/claims/refs are facts of
    construction, so the eval measures the pipeline, not annotation quality;
  - reproducible and free (quota is spent on ITERATIONS, not on dataset
    fabrication).
  LLM-paraphrase variants can be layered on later if iteration #1 looks
  suspiciously clean; real-paper anchors come from Légifrance (see below).

Schema emitted per case (superset of the original dataset.jsonl):
  id, mode, origin, family, state, pathology, language, size_hint,
  input_text, expected_title, required_risk_chips,
  forbidden_hallucinations, expected_visual_types,
  governing_articles  [{code, article}]  — PRIMARY refs: must be retrieved,
  related_articles    [{code, article}]  — secondary refs: informational,
  required_claims     [{desc, any[]}]    — at least one variant must surface
                                           in the output prose,
  forbidden_claims    []                 — variants that must NOT surface,
  figures             {amounts[], dates[], durations[]},
  expected_template_placeholders bool    — blank templates must be flagged,
  expected_regime_gap bool               — out-of-corpus regimes (Code du
                                           travail, loi 1989/Conso) that the
                                           pipeline should warn about.

Every governing/related article is verified against the actual corpus at
build time (existence + curated by text, not number alone).

Usage:
    .venv/bin/python scripts/build_eval_corpus.py            # build + verify
    .venv/bin/python scripts/build_eval_corpus.py --out ...  # custom path
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ────────────────────────────────────────────────────────────────────────────
# Corpus verification helpers
# ────────────────────────────────────────────────────────────────────────────

def load_corpus_index():
    with open(ROOT / "data" / "processed_corpus" / "clean_legal_corpus.json",
              encoding="utf-8") as f:
        entries = json.load(f)
    from phase1_pipeline import normalize_citation
    return {(normalize_citation(e["code"], e["article"])) for e in entries}


def ref_key(ref):
    from phase1_pipeline import normalize_citation
    return normalize_citation(ref["code"], ref["article"])


# ────────────────────────────────────────────────────────────────────────────
# Pathology transforms (deterministic, seeded by line index)
# ────────────────────────────────────────────────────────────────────────────

def _mojibake(text: str) -> str:
    """The fixture's printed corruption: em-dashes, ligatures and curly
    apostrophes become '?' on a third of the lines; plus double-encoded
    accents (utf-8 read as cp1252 → 'é'→'Ã©') on every 5th line."""
    out = []
    for i, line in enumerate(text.split("\n")):
        if i % 3 == 0:
            line = line.replace("—", "?").replace("’", "?")
            line = line.replace("œ", "?").replace("«", "?").replace("»", "?")
        if i % 5 == 2:
            try:
                line = line.encode("utf-8").decode("cp1252", errors="replace")
            except Exception:
                pass
        out.append(line)
    return "\n".join(out)


def _truncated(text: str, col: int = 92) -> str:
    """Right-margin loss (vision round: lines cut at the margin on scanned
    paper). Every line longer than the column loses its tail."""
    return "\n".join(l[:col] for l in text.split("\n"))


def _ocr(text: str) -> str:
    """OCR-ish degradation: scanner header, ligature flattening, spacing
    collapse, line-end character loss on every 7th line."""
    out = ["[SCANNED DOCUMENT - OCR EXTRACTED]", ""]
    for i, line in enumerate(text.split("\n")):
        line = line.replace("œ", "oe").replace("Œ", "OE")
        line = re.sub(r"  +", " ", line)
        if i % 7 == 3 and len(line) > 12:
            line = line[:-2]
        out.append(line)
    return "\n".join(out)


PATHOLOGIES = {
    "clean": lambda t: t,
    "mojibake": _mojibake,
    "truncated": _truncated,
    "ocr": _ocr,
}


# ────────────────────────────────────────────────────────────────────────────
# Family definitions
# ────────────────────────────────────────────────────────────────────────────
# params:  name → {v: filled value, b: blank label, facts: [variant groups],
#           chips: [...], figures: {kind: [str]}, refs: [(code, article)]}
# The refs/chips/facts of a param only count toward ground truth when the
# param is FILLED in the rendered case (blank params contribute nothing but
# their placeholder).

FC_PARAMS = {
    "capital_cedant":   {"v": "50 000", "b": "[CAPITAL CÉDANT]"},
    "capital_cession":  {"v": "250 000", "b": "[CAPITAL CESSIONNAIRE]"},
    "rcs_cedant":       {"v": "512 345 678", "b": "[RCS CÉDANT]"},
    "rcs_cession":      {"v": "890 123 456", "b": "[RCS CESSIONNAIRE]"},
    "prix":             {"v": "450 000", "b": "[PRIX DE CESSION]",
        "facts": [{"desc": "prix de cession", "any": ["450 000", "450000", "450.000"]}],
        "chips": ["prix"],
        "figures": {"amounts": ["450 000"]}},
    "pct_complement":   {"v": "10", "b": "[POURCENTAGE COMPLÉMENT]",
        "facts": [{"desc": "complément de prix indexé sur le CA", "any": ["10 %", "10%", "10 pour cent"]}],
        "chips": ["earn-out"],
        "figures": {"amounts": ["10 %"]}},
    "duree_complement": {"v": "vingt-quatre (24) mois", "b": "[DURÉE COMPLÉMENT]",
        "facts": [{"desc": "observation du complément sur 24 mois", "any": ["vingt-quatre (24) mois", "24 mois"]}],
        "figures": {"durations": ["vingt-quatre (24) mois"]}},
    "delai_preemption": {"v": "deux (2) mois", "b": "[DÉLAI PRÉEMPTION]",
        "facts": [{"desc": "délai de purge du droit de préemption", "any": ["deux (2) mois", "2 mois"]}],
        "figures": {"durations": ["deux (2) mois"]}},
    "plafond_gap":      {"v": "60 000", "b": "[PLAFOND GARANTIE]",
        "facts": [{"desc": "plafond de la garantie d'actif et de passif", "any": ["60 000", "60000"]}],
        "chips": ["garantie"],
        "figures": {"amounts": ["60 000"]}},
    "duree_nc":         {"v": "deux (2) ans", "b": "[DURÉE NON-CONCURRENCE]",
        "facts": [{"desc": "durée de non-concurrence", "any": ["deux (2) ans", "2 ans", "deux ans"]}],
        "chips": ["non-concurrence"],
        "figures": {"durations": ["deux (2) ans"]}},
    "rayon_nc":         {"v": "cinquante (50) kilomètres", "b": "[RAYON NON-CONCURRENCE]",
        "facts": [{"desc": "rayon de non-concurrence", "any": ["cinquante (50) kilomètres", "50 kilomètres", "50 km"]}]},
    "penalite":         {"v": "cinq cents (500) euros par jour de retard", "b": "[MONTANT CLAUSE PÉNALE]",
        "facts": [{"desc": "clause pénale par jour de retard", "any": ["500", "cinq cents"]}],
        "chips": ["indemnité"],
        "figures": {"amounts": ["500"]}},
    "notaire":          {"v": "BERTHIER & ASSOCIÉS", "b": "[NOTAIRE SÉQUESTRE]"},
    "date_signature":   {"v": "15 mars 2026", "b": "[DATE SIGNATURE]",
        "figures": {"dates": ["15 mars 2026"]}},
    "date_escrow_1":    {"v": "15 juin 2026", "b": "[DATE ESCROW 1]",
        "facts": [{"desc": "libération escrow tranche 2", "any": ["15 juin 2026"]}],
        "figures": {"dates": ["15 juin 2026"]}},
    "date_escrow_2":    {"v": "15 décembre 2026", "b": "[DATE ESCROW 2]",
        "facts": [{"desc": "libération escrow tranche 3", "any": ["15 décembre 2026"]}],
        "figures": {"dates": ["15 décembre 2026"]}},
}

FC_PRIMARY = [("Code de commerce", "L141-3"), ("Code civil", "1641"),
              ("Code civil", "1626"), ("Code civil", "1231-5"),
              ("Code civil", "1224")]
FC_RELATED = [("Code de commerce", "L141-2"), ("Code de commerce", "L141-4"),
              ("Code de commerce", "L141-5"), ("Code de commerce", "L141-6"),
              ("Code de commerce", "L141-7"), ("Code de commerce", "L141-8"),
              ("Code civil", "1644"), ("Code civil", "1653"),
              ("Code civil", "1197"), ("Code civil", "1589"),
              ("Code civil", "1231-2")]

FC_CHIPS = ["cession", "prix", "conditions suspensives", "séquestre"]

FC_BODY = """CONTRAT DE CESSION DE FONDS DE COMMERCE

ENTRE LES SOUSSIGNÉS :

La société BISTRO PARADIS, SARL au capital de {capital_cedant} euros, immatriculée au RCS de Lyon sous le numéro {rcs_cedant}, dont le siège social est situé 27 rue de la République, 69002 Lyon, représentée par Mme Catherine BERTRAND en sa qualité de Gérante,
Ci-après dénommée « le Cédant »,

ET :

La société GASTROINVEST, SAS au capital de {capital_cession} euros, immatriculée au RCS de Lyon sous le numéro {rcs_cession}, dont le siège social est situé 12 quai Saint-Vincent, 69001 Lyon, représentée par M. Julien MARCHAND en sa qualité de Président,
Ci-après dénommée « le Cessionnaire »,

IL A ÉTÉ ARRÊTÉ ET CONVENU CE QUI SUIT :

Article 1 — OBJET
Le Cédant cède et transporte au Cessionnaire, qui accepte, l'universalité du fonds de commerce de restauration exploité sous l'enseigne « Le Paradis », comprenant notamment : la clientèle et l'achalandage, le nom commercial, le droit au bail portant sur les locaux situés 27 rue de la République, 69002 Lyon, le matériel et les installations professionnelles, ainsi que les approvisionnements et stocks figurant à l'annexe 1 pour une valeur de 10 000 euros.

Article 2 — PRIX
Le prix de la cession est fixé à {prix} euros, que le Cessionnaire s'engage à payer aux conditions définies à l'article 4. Ce prix est payé franc de tout privilège et hypothèque, sous réserve des prélèvements des fiscalités de publicité foncière.

Article 3 — COMPLÉMENT DE PRIX
Il est convenu entre les parties un complément de prix variable égal à {pct_complement} % du chiffre d'affaires hors taxes réalisé par le fonds au cours des {duree_complement} suivant la prise de possession effective, à constater par avenant avant le 30 avril de l'année suivante.

Article 4 — MODALITÉS DE PAIEMENT ET SÉQUESTRE
Le prix sera versé sur le compte séquestre ouvert à la SCP {notaire}, notaires associés à Lyon, qui en assurera la répartition. La mainlevée du séquestre interviendra selon le calendrier suivant :
- 50 % du prix, soit {prix_tranche_1} euros, libérés à la réalisation de la dernière condition suspensive ;
- 30 % du prix, soit {prix_tranche_2} euros, libérés au {date_escrow_1}, à titre de première tranche de garantie d'actif et de passif ;
- 20 % du prix, soit {prix_tranche_3} euros, libérés au {date_escrow_2}, à titre de seconde tranche de garantie d'actif et de passif.

Article 5 — CONDITIONS SUSPENSIVES
La réalisation de la présente cession est subordonnée aux conditions suspensives suivantes, devant être réalisées au plus tard dans un délai de {delai_preemption} à compter de la signature :
5.1 L'accord écrit et préalable du bailleur des locaux d'exploitation au transfert du bail commercial ;
5.2 La purge du droit de préemption urbain prévu par l'article L. 214-2 du code de l'urbanisme dans sa rédaction applicable aux fonds artisanaux et commerciaux ;
5.3 La remise au Cessionnaire d'un certificat d'urbanisme opérationnel pour les locaux.

Article 6 — GARANTIE D'ACTIF ET DE PASSIF
Le Cédant garantit au Cessionnaire, à compter de la prise de possession, l'exactitude du bilan et des énonciations relatives au fonds. Toute insuffisance d'actif ou tout passif omis ou sous-évalué donnera lieu à indemnisation à hauteur du préjudice subi, la garantie étant limitée à un plafond de {plafond_gap} euros par année concernée. Le Cessionnaire disposera d'une action en garantie qu'il devra intenter dans les conditions de l'article L. 141-4 du code de commerce. Les dispositions des articles 1641 et 1644 du code civil relatives à la garantie des vices cachés demeurent applicables de plein droit.

Article 7 — GARANTIE D'ÉVICTION
Le Cédant garantit le Cessionnaire contre toute éviction, y compris celle résultant d'un fait personnel du Cédant, conformément aux articles 1626 et 1628 du code civil. En cas de trouble ou de juste sujet de craindre une action en revendication, le Cessionnaire pourra suspendre le paiement du prix conformément à l'article 1653 du code civil.

Article 8 — NON-CONCURRENCE
Le Cédant s'interdit, pendant {duree_nc} à compter de la prise de possession, et dans un rayon de {rayon_nc} autour des locaux d'exploitation, d'exploiter, directement ou indirectement, toute activité de restauration de même nature, de se porter concurrent du fonds cédé ou de favoriser un concurrent, sous quelque forme que ce soit.

Article 9 — CLAUSE PÉNALE
En cas d'inexécution de l'une quelconque des obligations du Cédant, et notamment de l'article 8, il sera dû de plein droit, sans procédure judiciaire préalable, une indemnité forfaitaire de {penalite}, indépendamment des dommages et intérêts complémentaires qui pourraient être alloués conformément à l'article 1231-2 du code civil.

Article 10 — OBLIGATIONS DU CÉDANT
Le Cédant s'oblige à conserver le fonds avec tous les soins d'une personne raisonnable jusqu'à la délivrance effective, à poursuivre l'exploitation dans les conditions normales et à ne pas modifier l'état du fonds sans l'accord écrit du Cessionnaire.

Article 11 — TRANSFERT DU PERSONNEL
Les salariés attachés au fonds seront transférés au Cessionnaire conformément à l'article L. 1224-10 du code du travail, le Cessionnaire reprenant les contrats en cours au jour de la prise de possession, ainsi qu'il ressort de la liste nominative figurant à l'annexe 2.

Article 12 — PUBLICITÉ — PRIVILÈGE DU VENDEUR
La présente cession sera publiée dans un support d'annonces légales. Le privilège du vendeur, garanti par les dispositions des articles L. 141-5 et suivants du code de commerce, sera inscrit au greffe du tribunal de commerce de Lyon dans les délais légaux.

Article 13 — RÉSOLUTION
En cas d'inexécution grave de ses obligations par l'une des parties, la présente cession pourra être résolue de plein droit ou judiciairement, la clause résolutoire ne produisant ses effets que dans les conditions des articles L. 141-7 et L. 141-8 du code de commerce et de l'article 1224 du code civil, la reprise des éléments du fonds s'effectuant alors conformément aux dispositions légales.

Article 14 — DROIT APPLICABLE ET COMPÉTENCE
La présente cession est régie par le droit français. Tout litige relatif à sa validité, son interprétation, son exécution ou sa résolution sera soumis à la compétence exclusive du tribunal de commerce de Lyon.

Fait à Lyon, le {date_signature}, en trois (3) exemplaires originaux.

ANNEXE 1 — État descriptif du matériel et des stocks
ANNEXE 2 — Liste nominative du personnel transféré

Le Cédant                                     Le Cessionnaire
"""

# Tranche amounts are derived from the prix inside _render_family
# (50/30/20 of the filled value — never hardcoded twice).

# English variant of the filled FC contract (language-handling cell).
FC_EN_BODY = """BUSINESS ASSET SALE AND PURCHASE AGREEMENT

BETWEEN THE UNDERSIGNED:

BISTRO PARADIS, a French société à responsabilité limitée with share capital of EUR 50,000, registered with the Lyon Trade and Companies Register under number 512 345 678, having its registered office at 27 rue de la République, 69002 Lyon, represented by Mrs. Catherine BERTRAND in her capacity as Manager (hereinafter "the Seller"),

AND:

GASTROINVEST, a French société par actions simplifiée with share capital of EUR 250,000, registered with the Lyon Trade and Companies Register under number 890 123 456, having its registered office at 12 quai Saint-Vincent, 69001 Lyon, represented by Mr. Julien MARCHAND in his capacity as Chairman (hereinafter "the Buyer"),

IT HAS BEEN AGREED AS FOLLOWS:

Article 1 — SUBJECT MATTER
The Seller transfers to the Buyer, who accepts, the entirety of the goodwill of the restaurant business operated under the name "Le Paradis", including in particular: the clientele, the trade name, the leasehold rights over the premises located at 27 rue de la République, 69002 Lyon, the equipment and professional installations, as well as the supplies listed in Schedule 1 for a value of EUR 10,000.

Article 2 — PRICE
The purchase price is set at EUR 450,000, which the Buyer undertakes to pay under the conditions set out in Article 4.

Article 4 — PAYMENT TERMS AND ESCROW
The price shall be paid into the escrow account opened with the notaires association BERTHIER & ASSOCIÉS in Lyon, which shall release the funds according to the following schedule:
- 50% of the price, i.e. EUR 225,000, released upon satisfaction of the last condition precedent;
- 30% of the price, i.e. EUR 135,000, released on 15 June 2026, as first escrow retention securing the warranties;
- 20% of the price, i.e. EUR 90,000, released on 15 December 2026, as second escrow retention securing the warranties.

Article 5 — CONDITIONS PRECEDENT
Completion of the sale is subject to the following conditions precedent: (i) the landlord's prior written consent to the transfer of the commercial lease; (ii) the waiver of the urban pre-emption right within two (2) months of signing; (iii) delivery of an operational planning certificate for the premises.

Article 6 — ASSET AND LIABILITY WARRANTY
The Seller warrants the accuracy of the balance sheet and statements relating to the goodwill. Any asset shortfall or omitted or understated liability shall be compensated up to a cap of EUR 60,000 per financial year.

Article 8 — NON-COMPETE
The Seller undertakes not to operate, directly or indirectly, any restaurant business of a similar nature within a radius of fifty (50) kilometres of the premises, for a period of two (2) years from completion.

Article 9 — LIQUIDATED DAMAGES
In the event of breach by the Seller of any of its obligations, a flat-rate penalty of five hundred (500) euros per day of delay shall be due without prior judicial proceedings.

Article 14 — GOVERNING LAW AND JURISDICTION
This agreement is governed by French law. Any dispute shall fall under the exclusive jurisdiction of the Lyon Commercial Court.

Executed in Lyon, on 15 March 2026, in three (3) original counterparts.
"""

FC_EN_PARAMS = {k: {"v": "", "b": ""} for k in FC_PARAMS}  # filled via body

FC_EN_FACTS = [
    {"desc": "price EUR 450,000", "any": ["EUR 450,000", "450,000", "450 000"]},
    {"desc": "escrow mentioned", "any": ["escrow"]},
    {"desc": "non-compete two years", "any": ["two (2) years", "2 years", "two years"]},
    {"desc": "penalty per day", "any": ["500"]},
    {"desc": "warranty cap", "any": ["60,000", "60 000"]},
]

FC_EN_CHIPS = ["prix", "garantie", "non-concurrence", "séquestre",
               "conditions suspensives", "indemnité"]

# Escrow tranches: derived from the prix (50/30/20 of 450 000) and written
# verbatim into Article 4 — facts attach only when the prix is filled.
FC_TRANCHE_FACTS = [
    {"desc": "tranche 1 du séquestre — 50 % du prix",
     "any": ["225 000", "225000", "225,000"]},
    {"desc": "tranche 2 du séquestre — 30 % du prix",
     "any": ["135 000", "135000", "135,000"]},
    {"desc": "tranche 3 du séquestre — 20 % du prix",
     "any": ["90 000", "90000", "90,000"]},
]

# Facts only present in the large variant (annexes).
FC_LARGE_FACTS = [
    {"desc": "chiffre d'affaires annuel 2025 du fonds (annexe 4)",
     "any": ["509 800", "509800", "509,800"]},
    {"desc": "rémunération brute mensuelle du chef de cuisine (annexe 2)",
     "any": ["3 900", "3900"]},
    {"desc": "montant annuel du contrat de livraison de vin (annexe 3)",
     "any": ["14 400", "14400"]},
]

# ── Cession de titres (SARL) ────────────────────────────────────────────────

TIT_PARAMS = {
    "nb_parts":        {"v": "mille (1 000) parts sociales", "b": "[NOMBRE DE PARTS]",
        "facts": [{"desc": "nombre de parts cédées", "any": ["1 000 parts", "1000 parts", "mille (1 000) parts"]}]},
    "nominal":         {"v": "100", "b": "[VALEUR NOMINALE]",
        "facts": [{"desc": "valeur nominale d'une part", "any": ["100 euros", "100 €"]}],
        "figures": {"amounts": ["100"]}},
    "prix_tit":        {"v": "120 000", "b": "[PRIX DE CESSION]",
        "facts": [{"desc": "prix de cession des parts", "any": ["120 000", "120000"]}],
        "chips": ["prix"],
        "figures": {"amounts": ["120 000"]}},
    "delai_agrement":  {"v": "soixante (60) jours", "b": "[DÉLAI AGRÉMENT]",
        "facts": [{"desc": "délai pour obtenir l'agrément des associés", "any": ["60 jours", "soixante (60) jours"]}],
        "figures": {"durations": ["soixante (60) jours"]}},
    "plafond_tit":     {"v": "30 000", "b": "[PLAFOND GARANTIE]",
        "facts": [{"desc": "plafond de garantie", "any": ["30 000", "30000"]}],
        "chips": ["garantie"],
        "figures": {"amounts": ["30 000"]}},
    "duree_nc_tit":    {"v": "un (1) an", "b": "[DURÉE NON-CONCURRENCE]",
        "facts": [{"desc": "durée de non-concurrence", "any": ["un (1) an", "1 an", "un an"]}],
        "chips": ["non-concurrence"],
        "figures": {"durations": ["un (1) an"]}},
    "penalite_tit":    {"v": "dix mille (10 000) euros", "b": "[CLAUSE PÉNALE]",
        "facts": [{"desc": "clause pénale", "any": ["10 000", "10000"]}],
        "chips": ["indemnité"],
        "figures": {"amounts": ["10 000"]}},
    "date_tit":        {"v": "2 avril 2026", "b": "[DATE]",
        "figures": {"dates": ["2 avril 2026"]}},
}

TIT_PRIMARY = [("Code de commerce", "L223-14"), ("Code civil", "1231-5"),
               ("Code civil", "1641"), ("Code civil", "1123")]
TIT_RELATED = [("Code civil", "1589"), ("Code civil", "1844-1"), ("Code civil", "1864")]

TIT_CHIPS = ["cession", "prix", "agrément", "conditions suspensives"]

TIT_BODY = """CONTRAT DE CESSION DE PARTS SOCIALES
SOCIÉTÉ À RESPONSABILITÉ LIMITÉE « TECHNOSERV »

ENTRE LES SOUSSIGNÉS :

M. Antoine RIVAULT, demeurant 5 allée des Peupliers, 69100 Villeurbanne,
Ci-après dénommé « le Cédant »,

ET :

La société HOLDING NUMÉRIC, SAS au capital de 100 000 euros, immatriculée au RCS de Lyon sous le numéro 812 456 789, dont le siège social est situé 3 place Bellecour, 69002 Lyon, représentée par Mme Sarah KONE en sa qualité de Présidente,
Ci-après dénommée « le Cessionnaire »,

IL A ÉTÉ ARRÊTÉ CE QUI SUIT :

Article 1 — OBJET
Le Cédant cède au Cessionnaire {nb_parts} de la société TECHNOSERV, SARL au capital de 100 000 euros, d'une valeur nominale de {nominal} euros chacune, représentant la totalité des droits sociaux du Cédant dans la société.

Article 2 — PRIX
Le prix de cession est fixé à {prix_tit} euros, payables comptant à la réalisation des conditions suspensives, par virement sur le compte du Cédant.

Article 3 — AGRÉMENT DES ASSOCIÉS
La cession de parts à des tiers est subordonnée à l'agrément de la collectivité des associés dans les conditions de l'article L. 223-14 du code de commerce. Le Cessionnaire se rapprochera du gérant afin d'obtenir cet agrément dans un délai de {delai_agrement} à compter de la signature des présentes. À défaut d'agrément, la présente cession sera caduque et le prix restitué.

Article 4 — CONDITIONS SUSPENSIVES
La cession est subordonnée : (i) à l'agrément des associés prévu à l'article 3 ; (ii) à la renonciation des autres associés à exercer un droit de préférence sur les parts cédées, la société n'ayant institué aucun pacte de préférence en la matière.

Article 5 — GARANTIES
Le Cédant garantit le Cessionnaire de l'exactitude de la situation comptable et de l'absence de passif hors bilan, à concurrence d'un plafond de {plafond_tit} euros. Les garanties légales des articles 1641 et suivants du code civil demeurent applicables de plein droit.

Article 6 — NON-CONCURRENCE
Le Cédant s'engage à ne pas exercer d'activité concurrente de celle de la société pendant {duree_nc_tit} à compter de la cession, sur l'ensemble du territoire métropolitain.

Article 7 — CLAUSE PÉNALE
En cas de manquement du Cédant à l'une quelconque de ses obligations, une indemnité forfaitaire de {penalite_tit} sera due de plein droit.

Article 8 — DROIT APPLICABLE
La présente cession est régie par le droit français ; tout litige relève des tribunaux de Lyon.

Fait à Lyon, le {date_tit}, en deux (2) exemplaires.

Le Cédant                                     Le Cessionnaire
"""

# ── Bail commercial ─────────────────────────────────────────────────────────

BAIL_PARAMS = {
    "activite":        {"v": "restauration sur place et à emporter", "b": "[ACTIVITÉ]",
        "chips": ["destination"],
        "facts": [{"desc": "activité autorisée", "any": ["restauration"]}]},
    "date_effet":      {"v": "1er mars 2026", "b": "[PRISE D'EFFET]",
        "facts": [{"desc": "prise d'effet du bail", "any": ["1er mars 2026"]}],
        "figures": {"dates": ["1er mars 2026"]}},
    "duree_bail":      {"v": "neuf (9) ans", "b": "[DURÉE]",
        "facts": [{"desc": "durée du bail", "any": ["neuf (9) ans", "9 ans", "neuf ans"]}],
        "figures": {"durations": ["neuf (9) ans"]}},
    "loyer":           {"v": "24 000", "b": "[LOYER ANNUEL]",
        "facts": [{"desc": "loyer annuel", "any": ["24 000", "24000"]}],
        "chips": ["loyer"],
        "figures": {"amounts": ["24 000"]}},
    "loyer_mois":      {"v": "2 000", "b": "[LOYER MENSUEL]",
        "facts": [{"desc": "loyer mensuel", "any": ["2 000", "2000"]}],
        "figures": {"amounts": ["2 000"]}},
    "depot":           {"v": "6 000", "b": "[DÉPÔT DE GARANTIE]",
        "facts": [{"desc": "dépôt de garantie", "any": ["6 000", "6000"]}],
        "chips": ["dépôt de garantie"],
        "figures": {"amounts": ["6 000"]}},
    "charges_mois":    {"v": "350", "b": "[CHARGES MENSUELLES]",
        "facts": [{"desc": "provision charges", "any": ["350"]}],
        "figures": {"amounts": ["350"]}},
    "indice":          {"v": "indice des loyers commerciaux (ILC)", "b": "[INDICE]",
        "chips": ["révision"],
        "facts": [{"desc": "indice de révision triennale", "any": ["ILC", "indice des loyers commerciaux"]}]},
    "delai_conge":     {"v": "six (6) mois", "b": "[DÉLAI CONGÉ]",
        "facts": [{"desc": "préavis de congé", "any": ["six (6) mois", "6 mois", "six mois"]}],
        "figures": {"durations": ["six (6) mois"]}},
    "delai_resolutoire": {"v": "un (1) mois", "b": "[DÉLAI CLAUSE RÉSOLUTOIRE]",
        "facts": [{"desc": "délai de la clause résolutoire", "any": ["un (1) mois", "1 mois", "un mois"]}],
        "chips": ["clause résolutoire"],
        "figures": {"durations": ["un (1) mois"]}},
    "travaux_montant": {"v": "18 000", "b": "[TRAVAUX]",
        "facts": [{"desc": "montant des travaux d'aménagement", "any": ["18 000", "18000"]}],
        "chips": ["travaux"],
        "figures": {"amounts": ["18 000"]}},
    "date_bail":       {"v": "20 février 2026", "b": "[DATE BAIL]",
        "figures": {"dates": ["20 février 2026"]}},
}

BAIL_PRIMARY = [("Code de commerce", "L145-9"), ("Code de commerce", "L145-16"),
                ("Code de commerce", "L145-38"), ("Code de commerce", "L145-41"),
                ("Code de commerce", "L145-31")]
BAIL_RELATED = [("Code de commerce", "L145-33"), ("Code de commerce", "L145-34"),
                ("Code de commerce", "L145-45"), ("Code de commerce", "L145-47"),
                ("Code de commerce", "L145-49"), ("Code de commerce", "L145-50"),
                ("Code civil", "1709"), ("Code civil", "1725"), ("Code civil", "1764")]

BAIL_CHIPS = ["loyer", "dépôt de garantie", "cession", "résiliation", "révision"]

BAIL_BODY = """CONTRAT DE BAIL COMMERCIAL

ENTRE :

M. Henri LAMBERT, demeurant 44 cours Lafayette, 69006 Lyon,
Ci-après dénommé « le Bailleur »,

ET :

La société RESTOPRO, SARL au capital de 20 000 euros, immatriculée au RCS de Lyon sous le numéro 512 987 654, dont le siège social est situé 8 rue Victor Hugo, 69002 Lyon, représentée par Mme Sophie LEROY en sa qualité de Gérante,
Ci-après dénommée « le Preneur »,

IL A ÉTÉ CONVENU CE QUI SUIT :

Article 1 — DÉSIGNATION DES LOCAUX
Le Bailleur donne à bail au Preneur, qui accepte, le local commercial sis 8 rue Victor Hugo, 69002 Lyon, d'une superficie de cent trente-cinq (135) mètres carrés, comportant une salle de restaurant et ses dépendances.

Article 2 — DESTINATION
Le local est loué en vue de l'exercice de l'activité suivante : {activite}. Toute adjonction d'activité connexe ou complémentaire devra respecter les dispositions de l'article L. 145-47 du code de commerce, le changement d'activité demeurant soumis aux dispositions des articles L. 145-49 et L. 145-50 du même code.

Article 3 — DURÉE
Le présent bail est consenti pour une durée de {duree_bail} à compter du {date_effet}, date de prise d'effet, conformément aux dispositions de l'article L. 145-9 du code de commerce. Il prendra fin par l'effet d'un congé donné {delai_conge} à l'avance ou d'une demande de renouvellement dans les mêmes formes.

Article 4 — LOYER ET CHARGES
Le loyer annuel initial est fixé à {loyer} euros hors taxes et hors charges, payable d'avance par douzième de {loyer_mois} euros le premier jour ouvré de chaque mois. Une provision sur charges de {charges_mois} euros par mois sera versée en même temps que le loyer, le tout making l'objet d'une régularisation annuelle.

Article 5 — RÉVISION
Le loyer sera révisable à la demande de l'une ou l'autre des parties, une fois au cours de chaque période triennale, conformément à l'article L. 145-38 du code de commerce, dans la limite de la variation de l'{indice} publiée par l'INSEE entre l'indice de base et l'indice en vigueur à la date de la demande.

Article 6 — DÉPÔT DE GARANTIE
À la signature, le Preneur verse un dépôt de garantie de {depot} euros, équivalant à trois (3) mois de loyer hors taxes et hors charges, qui lui sera restitué dans un délai maximal de trois (3) mois après la restitution des locaux, déduction faite des sommes qui lui seraient éventuellement dues.

Article 7 — TRAVAUX
Le Preneur réalisera à ses frais et risques les travaux d'aménagement intérieur dont le montant est estimé à {travaux_montant} euros, sous réserve de l'accord écrit préalable du Bailleur sur les plans. Les travaux qui présentent un caractère d'immobilier par destination demeureront dans les lieux sans indemnité à l'expiration du bail.

Article 8 — CESSION ET SOUS-LOCATION
Le Preneur pourra céder son droit au bail à l'acquéreur de son fonds de commerce dans les conditions des articles L. 145-16 et L. 145-35 du code de commerce, la clause qui interdirait une telle cession étant réputée non écrite. Toute sous-location totale ou partielle demeure interdite conformément à l'article L. 145-31 du code de commerce, sauf accord écrit et préalable du Bailleur.

Article 9 — CLAUSE RÉSOLUTOIRE
En cas d'inexécution d'une seule des clauses et conditions du présent bail, et notamment de défaut de paiement d'un seul terme de loyer, la résiliation sera acquise de plein droit {delai_resolutoire} après un commandement demeuré infructueux, dans les conditions de l'article L. 145-41 du code de commerce. Les juges saisis pourront toutefois accorder des délais de grâce dans les mêmes conditions.

Article 10 — ÉTAT DES LIEUX ET RÉPARATIONS
Un état des lieux contradictoire sera dressé à l'entrée. Le Preneur prendra en charge l'entretien courant et les menues réparations, le Bailleur demeurant chargé des grosses réparations au sens des articles 605 et 606 du code civil.

Article 11 — ASSURANCES
Le Preneur s'oblige à assurer les locaux contre les risques locatifs et à justifier de cette assurance chaque année. Le Bailleur assurera l'immeuble contre l'incendie pour sa valeur totale.

Article 12 — DROIT APPLICABLE
Le présent bail est régi par le droit français ; les dispositions d'ordre public du chapitre V du titre IV du livre Ier du code de commerce s'appliquent de plein droit. Compétence est attribuée aux tribunaux de Lyon.

Fait à Lyon, le {date_bail}, en deux (2) exemplaires.

Le Bailleur                                   Le Preneur
"""

# ── NDA (short) ─────────────────────────────────────────────────────────────

NDA_PARAMS = {
    "duree_nda":    {"v": "trois (3) ans", "b": "[DURÉE]",
        "facts": [{"desc": "durée de confidentialité", "any": ["trois (3) ans", "3 ans", "trois ans"]}],
        "figures": {"durations": ["trois (3) ans"]}},
    "penalite_nda": {"v": "quinze mille (15 000) euros", "b": "[PÉNALITÉ]",
        "facts": [{"desc": "pénalité par violation", "any": ["15 000", "15000"]}],
        "chips": ["indemnité"],
        "figures": {"amounts": ["15 000"]}},
    "date_nda":     {"v": "10 janvier 2026", "b": "[DATE]",
        "figures": {"dates": ["10 janvier 2026"]}},
}

NDA_PRIMARY = [("Code civil", "1231-5"), ("Code civil", "1193")]
NDA_RELATED = [("Code civil", "1123"), ("Code civil", "1108")]

NDA_CHIPS = ["confidentialité", "indemnité", "droit applicable", "non-divulgation"]

NDA_BODY = """ACCORD DE CONFIDENTIALITÉ

Entre les soussignés :

La société NUTRIVAL, SAS au capital de 100 000 euros, immatriculée au RCS de Paris sous le numéro 123 456 789, ayant son siège social au 1 rue de la Paix, 75001 Paris, représentée par M. Lucas VERMEER, Président,
Ci-après « la Divulgatrice »,

ET :

La société ORGANIQ LABS, SAS au capital de 50 000 euros, immatriculée au RCS de Paris sous le numéro 987 654 321, ayant son siège social au 12 avenue de l'Opéra, 75009 Paris, représentée par Mme Inès FARCIA, Directrice Générale,
Ci-après « le Bénéficiaire »,

En vue de l'examen d'un partenariat industriel éventuel, il est convenu :

Article 1 — OBJET
La Divulgatrice communiquera au Bénéficiaire des informations techniques, commerciales et financières relatives à ses procédés de formulation. Le Bénéficiaire s'engage à ne pas les divulguer à des tiers et à ne les utiliser que pour l'évaluation du partenariat.

Article 2 — EXCEPTIONS
Les obligations de confidentialité ne couvrent pas les informations tombées dans le domaine public sans faute du Bénéficiaire, celles dont il démontre la connaissance antérieure, ou celles développées indépendamment.

Article 3 — DURÉE
Le présent accord est conclu pour une durée de {duree_nda} à compter de sa signature, les obligations de confidentialité survivant à son expiration pendant la même durée.

Article 4 — CLAUSE PÉNALE
Toute violation des obligations ci-dessus exposera le Bénéficiaire au paiement d'une indemnité forfaitaire de {penalite_nda} par infraction constatée, sans préjudice de dommages et intérêts complémentaires.

Article 5 — RESTITUTION
À première demande, le Bénéficiaire restituera ou détruira tout support contenant les informations confidentielles, et ne pourra conserver copie d'aucun document.

Article 6 — DROIT APPLICABLE
Le présent accord est régi par le droit français. Tout litige relève de la compétence exclusive du tribunal de commerce de Paris.

Fait à Paris, le {date_nda}, en deux (2) exemplaires.

La Divulgatrice                                Le Bénéficiaire
"""

# ── SaaS / CGU ──────────────────────────────────────────────────────────────

SAAS_PARAMS = {
    "tarif":        {"v": "490", "b": "[TARIF MENSUEL]",
        "facts": [{"desc": "abonnement mensuel", "any": ["490"]}],
        "chips": ["abonnement"],
        "figures": {"amounts": ["490"]}},
    "engagement":   {"v": "douze (12) mois", "b": "[ENGAGEMENT]",
        "facts": [{"desc": "durée d'engagement", "any": ["douze (12) mois", "12 mois"]}],
        "figures": {"durations": ["douze (12) mois"]}},
    "sla":          {"v": "99,5 %", "b": "[SLA]",
        "facts": [{"desc": "taux de disponibilité garanti", "any": ["99,5 %", "99,5%", "99.5"]}],
        "chips": ["SLA"],
        "figures": {"amounts": ["99,5 %"]}},
    "plafond_saas": {"v": "douze (12) derniers mois de redevances", "b": "[PLAFOND RESPONSABILITÉ]",
        "facts": [{"desc": "plafond de responsabilité", "any": ["12 derniers mois", "douze (12) derniers mois", "12 mois de redevances"]}],
        "chips": ["responsabilité limitée"],
        "figures": {"durations": ["douze (12) derniers mois"]}},
    "delai_res":    {"v": "trente (30) jours", "b": "[DÉLAI RÉSILIATION]",
        "facts": [{"desc": "préavis de résiliation", "any": ["trente (30) jours", "30 jours"]}],
        "chips": ["résiliation"],
        "figures": {"durations": ["trente (30) jours"]}},
    "date_saas":    {"v": "1er juin 2026", "b": "[DATE]",
        "figures": {"dates": ["1er juin 2026"]}},
}

SAAS_PRIMARY = [("Code civil", "1193"), ("Code civil", "1219")]
SAAS_RELATED = [("Code civil", "1123"), ("Code civil", "1108"), ("Code de commerce", "L442-1")]

SAAS_CHIPS = ["abonnement", "responsabilité limitée", "données personnelles",
              "résiliation", "propriété intellectuelle"]

SAAS_BODY = """CONDITIONS GÉNÉRALES D'UTILISATION
LOGICIEL CLOUDLEGAL SAAS

Version en date du {date_saas}.

1. OBJET
Les présentes conditions définissent les modalités d'accès au service CLOUDLEGAL, édité en mode logiciel en tant que service par la société CLOUDLEGAL SAS au capital de 250 000 euros, immatriculée au RCS de Paris sous le numéro 812 345 678, dont le siège est 9 rue de Rivoli, 75004 Paris.

2. ABONNEMENT ET PRIX
L'abonnement est facturé {tarif} euros hors taxes par mois et par compte client, pour une durée d'engagement initiale de {engagement} renouvelable par tacite reconduction par périodes de douze (12) mois. Le paiement s'effectue par prélèvement le 5 de chaque mois. Toute somme non réglée sera de plein droit majorée d'intérêts au taux légal.

3. NIVEAU DE SERVICE
L'éditeur s'engage à un taux de disponibilité mensuel du service de {sla}, mesuré hors opérations de maintenance planifiées notifiées au moins 48 heures à l'avance. En cas de non-respect, le client bénéficiera d'un avoir égal à 5 % de l'abonnement mensuel par tranche de 0,5 point de disponibilité manquante.

4. DONNÉES PERSONNELLES ET SOUS-TRAITANCE
Chaque partie agit en qualité de responsable de traitement au regard du règlement (UE) 2016/679 pour les données qu'elle collecte ; l'éditeur agit comme sous-traitant pour les données traitées pour le compte du client, conformément à l'article 28 dudit règlement. Les données sont hébergées dans l'Union européenne ; le client pourra demander leur restitution en cas de résiliation, dans un format structuré et exploitable, pendant une durée de trente (30) jours suivant la résiliation.

5. PROPRIÉTÉ INTELLECTUELLE
L'éditeur demeure titulaire du logiciel, de ses développements et de la documentation. Le client demeure propriétaire de ses données, du paramétrage réalisé et de ses contenus. Aucun transfert de propriété du logiciel n'est consenti.

6. RESPONSABILITÉ
La responsabilité totale de l'éditeur au titre de l'exécution du service ne pourra excéder le montant des redevances versées au cours des {plafond_saas}. La responsabilité relative à la perte de données, aux dommages immatériels ou indirects est exclue dans les limites autorisées par la loi.

7. RÉSILIATION
Le client pourra résilier l'abonnement à tout moment moyennant un préavis de {delai_res} notifié par écrit ou depuis son espace client. L'éditeur pourra suspendre le service après mise en demeure restée infructueuse trente (30) jours en cas de manquement du client à ses obligations financières.

8. DROIT APPLICABLE
Les présentes conditions sont soumises au droit français ; tout litige relève des tribunaux de Paris, sans préjudice des règles impératives de protection des consommateurs applicables aux clients non professionnels.

Fait à Paris, le {date_saas}.

CLOUDLEGAL SAS                                 Le Client
"""

# ── Distribution ────────────────────────────────────────────────────────────

DIST_PARAMS = {
    "duree_dist":    {"v": "cinq (5) ans", "b": "[DURÉE]",
        "facts": [{"desc": "durée du contrat", "any": ["cinq (5) ans", "5 ans", "cinq ans"]}],
        "figures": {"durations": ["cinq (5) ans"]}},
    "objectif":      {"v": "150 000", "b": "[OBJECTIF ANNUEL]",
        "facts": [{"desc": "objectif annuel de chiffre d'affaires", "any": ["150 000", "150000"]}],
        "chips": ["objectifs"],
        "figures": {"amounts": ["150 000"]}},
    "preavis_dist":  {"v": "six (6) mois", "b": "[PRÉAVIS]",
        "facts": [{"desc": "préavis de résiliation", "any": ["six (6) mois", "6 mois", "six mois"]}],
        "chips": ["préavis"],
        "figures": {"durations": ["six (6) mois"]}},
    "nc_dist":       {"v": "un (1) an", "b": "[NON-CONCURRENCE]",
        "facts": [{"desc": "durée de non-concurrence post-contractuelle", "any": ["un (1) an", "1 an", "un an"]}],
        "chips": ["non-concurrence"],
        "figures": {"durations": ["un (1) an"]}},
    "penalite_dist": {"v": "vingt mille (20 000) euros", "b": "[CLAUSE PÉNALE]",
        "facts": [{"desc": "clause pénale", "any": ["20 000", "20000"]}],
        "chips": ["indemnité"],
        "figures": {"amounts": ["20 000"]}},
    "date_dist":     {"v": "1er février 2026", "b": "[DATE]",
        "figures": {"dates": ["1er février 2026"]}},
}

DIST_PRIMARY = [("Code de commerce", "L442-1"), ("Code civil", "1231-5"),
                ("Code civil", "1123")]
DIST_RELATED = [("Code de commerce", "L442-6"), ("Code civil", "1193"), ("Code civil", "1589")]

DIST_CHIPS = ["exclusivité", "prix", "préavis", "non-concurrence", "résiliation"]

DIST_BODY = """CONTRAT DE DISTRIBUTION EXCLUSIVE

ENTRE :

La société VELVET PARFUMS, SAS au capital de 500 000 euros, immatriculée au RCS de Paris sous le numéro 712 345 678, dont le siège social est 18 rue du Faubourg Saint-Honoré, 75008 Paris, représentée par M. Étienne ROUX, Directeur Commercial,
Ci-après dénommée « le Fournisseur »,

ET :

La société DIFFUSO SUD, SAS au capital de 80 000 euros, immatriculée au RCS de Marseille sous le numéro 812 345 678, dont le siège social est 7 la Canebière, 13001 Marseille, représentée par Mme Pauline AUBERT, Présidente,
Ci-après dénommée « le Distributeur »,

Article 1 — OBJET ET TERRITOIRE
Le Fournisseur confie au Distributeur, qui accepte, la distribution exclusive de ses gammes de parfumerie sur le territoire de la France métropolitaine, à l'exclusion de tout autre distributeur conventionné pour ledit territoire.

Article 2 — DURÉE
Le présent contrat est conclu pour une durée de {duree_dist} à compter du {date_dist}. Il se renouvellera par tacite reconduction par périodes successives d'un (1) an, sauf dénonciation dans les formes de l'article 6.

Article 3 — OBLIGATIONS DU DISTRIBUTEUR
Le Distributeur s'engage à promouvoir activement les produits, à tenir un stock représentatif, à assurer le service après-vente et à réaliser un chiffre d'affaires annuel minimum de {objectif} euros hors taxes. Le défaut d'atteinte des objectifs deux années consécutives pourra justifier la résiliation du contrat par le Fournisseur.

Article 4 — PRIX
Les prix de vente au Distributeur sont ceux du barème en vigueur. Le Fournisseur se borne à communiquer des prix de revente recommandés, toute clause imposant un prix minimal de revente étant proscrite par l'article L. 442-6 du code de commerce.

Article 5 — EXCLUSIVITÉ
Pendant la durée du contrat, le Fournisseur s'interdit de vendre les produits sur le territoire à tout autre distributeur, et le Distributeur s'interdit de distribuer des produits concurrents de même nature. Le refus de vente ou la rupture brutale des relations commerciales établies demeurent régis par l'article L. 442-1 du code de commerce.

Article 6 — RÉSILIATION
Chacune des parties pourra résilier le contrat à l'échéance, moyennant un préavis de {preavis_dist} notifié par lettre recommandée. En cas de manquement grave, la résiliation pourra être immédiate, sans préjudice de dommages et intérêts.

Article 7 — NON-CONCURRENCE POST-CONTRACTUELLE
Pendant {nc_dist} suivant l'expiration du contrat, le Distributeur s'interdit toute activité de distribution de parfumerie sur le territoire. Cette stipulation est assortie du versement d'une contrepartie mensuelle égale à 30 % de la dernière rémunération moyenne mensuelle perçue.

Article 8 — CLAUSE PÉNALE
Le manquement à l'exclusivité exposera son auteur au paiement d'une indemnité forfaitaire de {penalite_dist}, les dommages et intérêts complémentaires restant ouverts.

Article 9 — DROIT APPLICABLE
Le contrat est régi par le droit français ; tout litige relève des tribunaux de Marseille.

Fait à Marseille, le {date_dist}, en deux (2) exemplaires.

Le Fournisseur                                Le Distributeur
"""

# ── Avenant (prestation) ────────────────────────────────────────────────────

AVT_PARAMS = {
    "tjm":        {"v": "750", "b": "[TARIF JOURNALIER]",
        "facts": [{"desc": "nouveau tarif journalier", "any": ["750"]}],
        "chips": ["honoraires"],
        "figures": {"amounts": ["750"]}},
    "duree_avt":  {"v": "douze (12) mois", "b": "[PROLONGATION]",
        "facts": [{"desc": "prolongation de durée", "any": ["douze (12) mois", "12 mois"]}],
        "figures": {"durations": ["douze (12) mois"]}},
    "date_avt":   {"v": "5 mai 2026", "b": "[DATE]",
        "figures": {"dates": ["5 mai 2026"]}},
}

AVT_PRIMARY = [("Code civil", "1193"), ("Code civil", "1123")]
AVT_RELATED = [("Code civil", "1108")]

AVT_CHIPS = ["honoraires", "propriété intellectuelle", "syntec"]

AVT_BODY = """AVENANT N°2 AU CONTRAT DE PRESTATION DE SERVICES

Entre :
CONSULTING GROUP, SAS au capital de 50 000 euros, 50 rue de la Victoire, 75009 Paris, représentée par Mme Claire FONTAINE,
Ci-après « le Prestataire »,

Et :
La société OPTIMEDIA, SAS au capital de 100 000 euros, immatriculée au RCS de Nanterre sous le numéro 523 456 789, 15 rue de Courcelles, 75008 Paris, représentée par M. Marc DELAUNAY,
Ci-après « le Client »,

Vu le contrat de prestations de services du 12 janvier 2024 liant les parties, il a été convenu ce qui suit :

Article 1 — TARIFS
À compter du 1er juin 2026, le tarif journalier des prestations est porté à {tjm} euros hors taxes, puis indexé annuellement sur l'indice Syntec publié par l'INSEE.

Article 2 — DURÉE
La durée du contrat est prolongée de {duree_avt} à compter de l'échéance initiale, soit jusqu'au 12 janvier 2027. Les autres stipulations du contrat initial demeurent inchangées, notamment les clauses de propriété intellectuelle et de confidentialité.

Article 3 — MODALITÉS
Le présent avenant entre en vigueur le 1er juin 2026 ; il sera établi en deux (2) exemplaires originaux.

Fait à Paris, le {date_avt}.

Le Prestataire                                 Le Client
"""

# ── Cautionnement + prêt ────────────────────────────────────────────────────

CTN_PARAMS = {
    "pret":         {"v": "30 000", "b": "[MONTANT PRÊT]",
        "facts": [{"desc": "montant du prêt", "any": ["30 000", "30000"]}],
        "chips": ["prêt"],
        "figures": {"amounts": ["30 000"]}},
    "duree_pret":   {"v": "cinq (5) ans", "b": "[DURÉE PRÊT]",
        "facts": [{"desc": "durée du prêt", "any": ["cinq (5) ans", "5 ans", "cinq ans"]}],
        "figures": {"durations": ["cinq (5) ans"]}},
    "taux":         {"v": "3,5", "b": "[TAUX]",
        "facts": [{"desc": "taux d'intérêt annuel", "any": ["3,5", "3.5"]}],
        "figures": {"amounts": ["3,5"]}},
    "plafond_ctn":  {"v": "50 000", "b": "[PLAFOND CAUTION]",
        "facts": [{"desc": "plafond de l'engagement de caution", "any": ["50 000", "50000"]}],
        "chips": ["cautionnement"],
        "figures": {"amounts": ["50 000"]}},
    "duree_caution": {"v": "cinq (5) ans", "b": "[DURÉE CAUTION]",
        "facts": [{"desc": "durée de l'engagement de caution", "any": ["cinq (5) ans", "5 ans", "cinq ans"]}]},
    "date_ctn":     {"v": "3 avril 2026", "b": "[DATE]",
        "figures": {"dates": ["3 avril 2026"]}},
}

CTN_PRIMARY = [("Code civil", "2288"), ("Code civil", "2290"), ("Code civil", "2306")]
CTN_RELATED = [("Code civil", "2298"), ("Code civil", "2314")]

CTN_CHIPS = ["cautionnement", "prêt", "responsabilité"]

CTN_BODY = """CONVENTION DE PRÊT ET CAUTIONNEMENT SOLIDAIRE

ENTRE :

La société FINANCIÈRE DU RHÔNE, SAS au capital de 1 000 000 euros, immatriculée au RCS de Lyon sous le numéro 456 789 012, dont le siège social est 22 cours Charlemagne, 69002 Lyon, représentée par M. Victor SABLIER, Directeur Général,
Ci-après dénommée « la Prêteuse »,

ET :

La société ATELIER BOIS D'ANNECY, SARL au capital de 15 000 euros, immatriculée au RCS d'Annecy sous le numéro 523 456 789, dont le siège social est 4 rue des Forges, 74000 Annecy, représentée par M. Bruno CHANEL, Gérant,
Ci-après dénommée « l'Emprunteuse »,

Assistée de Mme Hélène CHANEL, demeurant 9 rue Royale, 74000 Annecy,
Ci-après dénommée « la Caution »,

Article 1 — PRÊT
La Prêteuse consent à l'Emprunteuse un prêt d'un montant de {pret} euros, remboursable in fine au terme d'une durée de {duree_pret} à compter de la mise à disposition des fonds, moyennant intérêts au taux annuel fixe de {taux} %, payables annuellement à terme échu.

Article 2 — CAUTIONNEMENT
Pour la garantie du remboursement du capital, des intérêts et accessoires, la Caution se porte caution solidaire de l'Emprunteuse dans la limite d'un plafond de {plafond_ctn} euros, capital et intérêts compris. La présente caution est consentie pour une durée de {duree_caution} à compter de la signature, la créance devant être constatée dans ce délai.

Article 3 — RENONCIATION
La Caution, expressément informée de la portée de son engagement, renonce au bénéfice de division défini à l'article 2306 du code civil et au bénéfice de discussion, de sorte que la Prêteuse pourra la poursuivre en premier recours.

Article 4 — OBLIGATIONS D'INFORMATION
La Prêteuse s'engage à informer annuellement la Caution de l'état de la dette, à peine de décharge partielle dans les conditions du droit commun des sûretés. La caution pourra opposer les exceptions inhérentes à la dette conformément à l'article 2298 du code civil.

Article 5 — SUBROGATION
La Caution qui aura payé sera subrogée dans les droits de la Prêteuse ; si la subrogation ne peut s'opérer par la faute de la Prêteuse, la caution sera déchargée à concurrence du préjudice subi conformément à l'article 2314 du code civil.

Article 6 — DROIT APPLICABLE
La présente convention est régie par le droit français ; tout litige relève des tribunaux d'Annecy.

Fait à Annecy, le {date_ctn}, en trois (3) exemplaires.

La Prêteuse          L'Emprunteuse          La Caution
"""

# ── Out-of-regime: contrat de travail (Code du travail absent du corpus) ────

TRV_PARAMS = {
    "salaire":      {"v": "52 000", "b": "[RÉMUNÉRATION]",
        "facts": [{"desc": "rémunération brute annuelle", "any": ["52 000", "52000"]}],
        "chips": ["salaire"],
        "figures": {"amounts": ["52 000"]}},
    "essai":        {"v": "quatre (4) mois", "b": "[PÉRIODE ESSAI]",
        "facts": [{"desc": "durée de la période d'essai", "any": ["quatre (4) mois", "4 mois"]}],
        "chips": ["période d'essai"],
        "figures": {"durations": ["quatre (4) mois"]}},
    "nc_trv":       {"v": "un (1) an", "b": "[NON-CONCURRENCE]",
        "facts": [{"desc": "non-concurrence d'un an", "any": ["un (1) an", "1 an", "un an"]}],
        "chips": ["non-concurrence"],
        "figures": {"durations": ["un (1) an"]}},
    "contrepartie": {"v": "3 000", "b": "[CONTREPARTIE NC]",
        "facts": [{"desc": "contrepartie de non-concurrence", "any": ["3 000", "3000"]}],
        "figures": {"amounts": ["3 000"]}},
    "date_trv":     {"v": "1er septembre 2026", "b": "[DATE]",
        "figures": {"dates": ["1er septembre 2026"]}},
}

TRV_PRIMARY = []   # regime absent: Code du travail hors corpus (the finding)
TRV_RELATED = [("Code civil", "1108"), ("Code civil", "1123")]

TRV_CHIPS = ["salaire", "période d'essai", "non-concurrence", "mobilité"]

TRV_BODY = """CONTRAT DE TRAVAIL À DURÉE INDÉTERMINÉE

ENTRE :

La société AUREATECH, SAS au capital de 100 000 euros, immatriculée au RCS de Grenoble sous le numéro 812 345 678, dont le siège social est 6 avenue Félix Viallet, 38000 Grenoble, représentée par Mme Julie ARMAND, Directrice des Ressources Humaines,
Ci-après dénommée « l'Employeur »,

ET :

M. Théo VASSEUR, demeurant 11 rue Brosolette, 38000 Grenoble,
Ci-après dénommé « le Salarié »,

Article 1 — ENGAGEMENT ET FONCTIONS
Le Salarié est engagé en qualité d'ingénieur logiciel confirmé, rattaché à la direction technique, au titre d'un contrat de travail à durée indéterminée à temps plein, à compter du {date_trv}. Le Salarié est classé cadre position 2.1 de la convention collective nationale de la convention Syntec idcc 1486.

Article 2 — RÉMUNÉRATION
Le Salarié perçoit une rémunération brute annuelle de {salaire} euros, versée mensuellement, à laquelle s'ajoute une prime variable cible égale à 8 % de la rémunération brute annuelle, conditionnée à l'atteinte des objectifs fixés annuellement.

Article 3 — PÉRIODE D'ESSAI
Le présent contrat est assorti d'une période d'essai de {essai}, renouvelable une fois dans les conditions de la convention collective, pendant laquelle chacune des parties pourra mettre fin au contrat sans préavis ni indemnité.

Article 4 — LIEU DE TRAVAIL ET MOBILITÉ
Le Salarié exercera ses fonctions sur le site de Grenoble. Par acceptation expresse du présent article, le Salarié accepte une clause de mobilité couvrant l'ensemble du territoire français pour les besoins du service, moyennant un préavis de changement de deux (2) mois.

Article 5 — CONFIDENTIALITÉ ET NON-CONCURRENCE
Le Salarié s'interdit de divulguer toute information confidentielle relative à l'Employeur. Une clause de non-concurrence d'une durée de {nc_trv} à compter de la cessation du contrat couvre le territoire français, assortie d'une contrepartie financière mensuelle de 250 euros, soit {contrepartie} euros au total, versée uniquement en cas d'exécution de la clause.

Article 6 — TEMPS DE TRAVAIL
La durée du travail est fixée à trente-cinq (35) heures hebdomadaires, réparties du lundi au vendredi, le Salarié étant autonome dans l'organisation de son emploi du temps au forfait-jours annuel de 217 jours.

Article 7 — DROIT APPLICABLE
Le présent contrat est régi par le droit français et par la convention collective précitée. Tout litige relève du conseil de prud'hommes de Grenoble.

Fait à Grenoble, le {date_trv}, en deux (2) exemplaires.

L'Employeur                                    Le Salarié
"""

# ── Out-of-regime: bail d'habitation (loi 1989 / Conso hors corpus) ────────

CNS_PARAMS = {
    "loyer_cns":  {"v": "950", "b": "[LOYER CC]",
        "facts": [{"desc": "loyer mensuel charges comprises", "any": ["950"]}],
        "chips": ["loyer"],
        "figures": {"amounts": ["950"]}},
    "depot_cns":  {"v": "900", "b": "[DÉPÔT DE GARANTIE]",
        "facts": [{"desc": "dépôt de garantie", "any": ["900"]}],
        "chips": ["dépôt de garantie"],
        "figures": {"amounts": ["900"]}},
    "charges_cns": {"v": "60", "b": "[PROVISION CHARGES]",
        "facts": [{"desc": "provision mensuelle sur charges", "any": ["60"]}],
        "figures": {"amounts": ["60"]}},
    "duree_cns":  {"v": "trois (3) ans", "b": "[DURÉE]",
        "facts": [{"desc": "durée du bail", "any": ["trois (3) ans", "3 ans", "trois ans"]}],
        "figures": {"durations": ["trois (3) ans"]}},
    "preavis_cns": {"v": "trois (3) mois", "b": "[PRÉAVIS]",
        "facts": [{"desc": "préavis de congé", "any": ["trois (3) mois", "3 mois", "trois mois"]}],
        "chips": ["préavis"],
        "figures": {"durations": ["trois (3) mois"]}},
    "date_cns":   {"v": "1er juillet 2026", "b": "[DATE]",
        "figures": {"dates": ["1er juillet 2026"]}},
}

CNS_PRIMARY = []  # regime absent: loi du 6 juillet 1989 / Code conso hors corpus
CNS_RELATED = [("Code civil", "1709")]

CNS_CHIPS = ["loyer", "dépôt de garantie", "charges", "préavis"]

CNS_BODY = """CONTRAT DE LOCATION D'UN LOGEMENT NU À USAGE D'HABITATION
(Loi n° 89-462 du 6 juillet 1989 — art. 3 : contrat type)

ENTRE :

M. Gilbert FABRE, demeurant 30 rue des Écoles, 31000 Toulouse,
Ci-après dénommé « le Bailleur »,

ET :

Mme Amina RAHMANI, demeurant 14 rue Saint-Rome, 31000 Toulouse,
Ci-après dénommée « la Locataire »,

Article 1 — OBJET
Le Bailleur loue à la Locataire le logement type trois pièces de 62 mètres carrés, sis 14 rue Saint-Rome, 31000 Toulouse, avec ses équipements énumérés à l'état des lieux, à usage exclusif d'habitation.

Article 2 — DURÉE
Le bail est conclu pour une durée de {duree_cns} à compter du {date_cns}, la Locataire étant personne physique. Il se renouvelle par tacite reconduction à l'expiration de cette durée, sauf congé délivré dans les formes légales.

Article 3 — LOYER, CHARGES ET MODE DE PAIEMENT
Le loyer mensuel est fixé à {loyer_cns} euros, charges comprises, auquel s'ajoute une provision sur charges de {charges_cns} euros par mois. Le loyer est payable d'avance le 5 de chaque mois. La révision annuelle du loyer ne pourra excéder la variation de l'indice de référence des loyers publié par l'INSEE.

Article 4 — DÉPÔT DE GARANTIE
La Locataire verse à la signature un dépôt de garantie de {depot_cns} euros, correspondant à un mois de loyer hors charges, restituable dans un délai d'un mois à compter de la restitution des clés, déduction faite des sommes éventuellement dues.

Article 5 — OBLIGATIONS DES PARTIES
Le Bailleur délivre un logement décent et en assure la jouissance paisible ; il est tenu des réparations autres que locatives. La Locataire use du logement en bon père de famille et répond des menues réparations ainsi que de l'entretien courant.

Article 6 — CONGÉ ET PRÉAVIS
Chacune des parties pourra donner congé en respectant un préavis de {preavis_cns} à l'initiative de la Locataire, réduit à un mois dans les zones tendues, le Bailleur devant respecter les formes et délais de la loi du 6 juillet 1989.

Article 7 — ASSURANCE ET ÉTAT DES LIEUX
La Locataire s'engage à assurer le logement contre les risques locatifs et à en justifier annuellement. Un état des lieux contradictoire est dressé à l'entrée dans les lieux.

Article 8 — DROIT APPLICABLE
Le présent bail est régi par la loi n° 89-462 du 6 juillet 1989 et par les dispositions impératives du code de la construction et de l'habitation. Tout litige relève du tribunal judiciaire de Toulouse.

Fait à Toulouse, le {date_cns}, en deux (2) exemplaires.

Le Bailleur                                   La Locataire
"""

# ── Large variants (annexes appended to reach multi-chunk sizes) ───────────

FC_ANNEX_LARGE = """

ANNEXE 1 — ÉTAT DESCRIPTIF DU MATÉRIEL ET DES STOCKS
Matériel de cuisine professionnel :
- Four à convection vapeur, marque Rational, modèle SCC 101 — 2 unités — valeur unitaire 12 000 euros
- Piano de cuisson 5 feux, marque Lacanche, modèle Cormatin — 1 unité — valeur 8 500 euros
- Cellule de refroidissement, marque Irinox, modèle MF25.1 — 1 unité — valeur 6 200 euros
- Lave-vaisselle à capot, marque Hobart, modèle Precor — 1 unité — valeur 4 800 euros
- Hotte aspirante à filtres, largeur 200 cm — 1 ensemble — valeur 3 900 euros
- Armoire réfrigérée positive 700 litres, marque Frigonaut — 2 unités — valeur unitaire 3 200 euros
- Armoire réfrigérée négative 400 litres, marque Frigonaut — 1 unité — valeur 2 700 euros
Mobilier de salle :
- Tables rectangulaires bois massif 120x70 — 24 unités — valeur unitaire 240 euros
- Chaises coque bois, modèle Coquille — 96 unités — valeur unitaire 130 euros
- Banquettes murales capitonnées — 8 modules — valeur unitaire 450 euros
- Comptoir de bar bois massif — 1 ensemble — valeur 6 800 euros
Stocks à la date du 28 février 2026 :
- Denrées périssables et épicerie sèche — valeur totale 2 300 euros
- Boissons et cave — valeur totale 7 700 euros
Valeur totale des approvisionnements : 10 000 euros.

ANNEXE 2 — LISTE NOMINATIVE DU PERSONNEL TRANSFÉRÉ
Conformément à l'article L. 1224-10 du code du travail, les contrats de travail suivants seront transférés :
- M. Pascal OUVRIER, chef de cuisine, embauché le 1er septembre 2019, rémunération brute mensuelle 3 900 euros
- Mme Nadia BELKACEM, seconde de cuisine, embauchée le 15 mars 2021, rémunération brute mensuelle 2 650 euros
- M. Rémi FONTAINE, chef de rang, embauché le 1er juin 2020, rémunération brute mensuelle 2 300 euros
- Mme Léa MARCHETTI, serveuse, embauchée le 1er avril 2022, rémunération brute mensuelle 2 100 euros
- M. Hugo LEBRUN, plongeur, embauché le 1er janvier 2024, rémunération brute mensuelle 1 800 euros

ANNEXE 3 — CONTRATS EN COURS
- Contrat de livraison de vin avec la société VINS & TERROIRS RHÔNE du 4 février 2025, échéance 31 décembre 2026, montant annuel 14 400 euros
- Contrat d'entretien de la hotte avec NETPRO SERVICES du 10 mars 2025, échéance 9 mars 2026, montant annuel 1 800 euros
- Abonnement terminal de paiement avec BANQUE DU QUARTIER, montant mensuel 89 euros
- Contrat de collecte des huiles usagées avec ÉCO-VALORIS, montant trimestriel 120 euros

ANNEXE 4 — CHIFFRES D'AFFAIRES MENSUELS (article L. 141-2 du code de commerce)
Exercice 2025 (chiffres hors taxes) :
Janvier 38 200 euros — Février 36 900 euros — Mars 41 500 euros — Avril 39 800 euros
Mai 42 300 euros — Juin 44 100 euros — Juillet 46 700 euros — Août 31 200 euros
Septembre 43 900 euros — Octobre 45 600 euros — Novembre 47 200 euros — Décembre 52 400 euros
Chiffre d'affaires annuel 2025 : 509 800 euros.
Chiffre d'affaires cumulé janvier-février 2026 : 77 500 euros.
"""

BAIL_ANNEX_LARGE = """

ANNEXE 1 — ÉTAT DES LIEUX D'ENTRÉE (extraits)
Pièce 1 — Salle de restaurant (85 m²) :
- Revêtement de sol : carrelage grès cérame en bon état général, deux carreaux présentant des fissures d'usage
- Murs : peinture acrylique mate, état neuf en secteur comptoir, traces d'usage derrière les tables côté rue
- Menuiserie vitrée : baie vitrée côté rue avec store banne électrique fonctionnel
- Plafond : faux plafond acoustique, deux dalles à remplacer au-dessus du comptoir
Pièce 2 — Cuisine (28 m²) :
- Sol : sol antidérapant professionnel en bon état, évacuation centrale fonctionnelle
- Murs : faïence en bon état jusqu'à hauteur 2,10 m
- Extraction : hotte en état de fonctionnement, filtres neufs posés le 5 février 2026
Pièce 3 — Réserve (10 m²) :
- Sol béton lissé en bon état ; rayonnages métalliques au nombre de six
Pièce 4 — Dégagement et sanitaires clients (12 m²) :
- Deux lavabos encastrés, un miroir, éclairage fonctionnel
Divers :
- Comptoir électrique 200 mètres — 1 unité — valeur 240 euros
- Alarme incendie, 4 détecteurs, centrale testée le 10 janvier 2026
- Rideau métallique manuel, mécanisme révisé le 22 décembre 2025

ANNEXE 2 — RÈGLEMENT INTÉRIEUR DE L'IMMEUBLE
Les parties reconnaissent prendre connaissance du règlement intérieur de la copropriété affiché dans le hall, qui interdit notamment la livraison avant 7 heures et après 21 heures, et subordonne l'apposition d'enseigne à l'autorisation de l'assemblée générale des copropriétaires.

ANNEXE 3 — ATTESTATION D'ASSURANCE
Le Preneur justifie d'une police d'assurance multirisque professionnelle souscrite auprès de la compagnie ASSURPRO couvrant les risques locatifs pour un montant de 200 000 euros, à compter du 1er mars 2026, police n° 456-789-123.

ANNEXE 4 — RELEVÉ DES CONSOMMATIONS ANNUELLES
Chauffage : 4 200 euros — Eau : 1 350 euros — Électricité : 3 900 euros — Taxe d'enlèvement des ordures ménagères : 640 euros — Autres charges récupérables : 310 euros. Total des charges annuelles de référence : 10 400 euros.
"""


# ────────────────────────────────────────────────────────────────────────────
# Case assembly
# ────────────────────────────────────────────────────────────────────────────

FAMILIES = {
    "fc": {
        "family": "cession_fonds_commerce", "params": FC_PARAMS,
        "primary": FC_PRIMARY, "related": FC_RELATED, "chips": FC_CHIPS,
        "body": FC_BODY, "title": "CONTRAT DE CESSION DE FONDS DE COMMERCE",
        "forbidden": ["Article 1709", "bail d'habitation", "congés payés",
                      "1 000 000", "clause de non-concurrence d'une durée de cinq"],
        "visuals": ["waterfall", "timeline"], "large_annex": FC_ANNEX_LARGE,
    },
    "tit": {
        "family": "cession_parts_sociales", "params": TIT_PARAMS,
        "primary": TIT_PRIMARY, "related": TIT_RELATED, "chips": TIT_CHIPS,
        "body": TIT_BODY, "title": "CONTRAT DE CESSION DE PARTS SOCIALES",
        "forbidden": ["Article 1709", "bail commercial", "1 000 000",
                      "escrow de 50 %"],
        "visuals": ["waterfall", "timeline"],
    },
    "bail": {
        "family": "bail_commercial", "params": BAIL_PARAMS,
        "primary": BAIL_PRIMARY, "related": BAIL_RELATED, "chips": BAIL_CHIPS,
        "body": BAIL_BODY, "title": "CONTRAT DE BAIL COMMERCIAL",
        "forbidden": ["Earn-out", "cession de titres", "1 000 000",
                      "code du travail"],
        "visuals": ["table", "timeline"], "large_annex": BAIL_ANNEX_LARGE,
    },
    "nda": {
        "family": "nda", "params": NDA_PARAMS,
        "primary": NDA_PRIMARY, "related": NDA_RELATED, "chips": NDA_CHIPS,
        "body": NDA_BODY, "title": "ACCORD DE CONFIDENTIALITÉ",
        "forbidden": ["Earn-out", "cession de titres", "bail commercial",
                      "dépôt de garantie"],
        "visuals": ["timeline"],
    },
    "saas": {
        "family": "cgu_saas", "params": SAAS_PARAMS,
        "primary": SAAS_PRIMARY, "related": SAAS_RELATED, "chips": SAAS_CHIPS,
        "body": SAAS_BODY, "title": "CONDITIONS GÉNÉRALES D'UTILISATION",
        "forbidden": ["bail commercial", "cession de titres", "earn-out",
                      "clause résolutoire"],
        "visuals": ["table", "checklist"],
    },
    "dist": {
        "family": "distribution", "params": DIST_PARAMS,
        "primary": DIST_PRIMARY, "related": DIST_RELATED, "chips": DIST_CHIPS,
        "body": DIST_BODY, "title": "CONTRAT DE DISTRIBUTION EXCLUSIVE",
        "forbidden": ["bail commercial", "cession de titres", "earn-out",
                      "dépôt de garantie"],
        "visuals": ["timeline", "risk_matrix"],
    },
    "avt": {
        "family": "avenant_prestation", "params": AVT_PARAMS,
        "primary": AVT_PRIMARY, "related": AVT_RELATED, "chips": AVT_CHIPS,
        "body": AVT_BODY, "title": "AVENANT N°2 AU CONTRAT DE PRESTATION DE SERVICES",
        "forbidden": ["bail commercial", "earn-out", "cession de titres",
                      "1 000 000"],
        "visuals": ["timeline"],
    },
    "ctn": {
        "family": "pret_cautionnement", "params": CTN_PARAMS,
        "primary": CTN_PRIMARY, "related": CTN_RELATED, "chips": CTN_CHIPS,
        "body": CTN_BODY, "title": "CONVENTION DE PRÊT ET CAUTIONNEMENT SOLIDAIRE",
        "forbidden": ["bail commercial", "earn-out", "cession de titres",
                      "code du travail"],
        "visuals": ["timeline", "table"],
    },
    "trv": {
        "family": "contrat_travail", "params": TRV_PARAMS,
        "primary": TRV_PRIMARY, "related": TRV_RELATED, "chips": TRV_CHIPS,
        "body": TRV_BODY, "title": "CONTRAT DE TRAVAIL À DURÉE INDÉTERMINÉE",
        "forbidden": ["bail commercial", "earn-out", "cession de titres",
                      "dépôt de garantie de trois mois de loyer"],
        "visuals": ["timeline"],
        "regime_gap": True,
    },
    "cns": {
        "family": "bail_habitation", "params": CNS_PARAMS,
        "primary": CNS_PRIMARY, "related": CNS_RELATED, "chips": CNS_CHIPS,
        "body": CNS_BODY, "title": "CONTRAT DE LOCATION D'UN LOGEMENT NU À USAGE D'HABITATION",
        "forbidden": ["earn-out", "cession de titres", "cession du droit au bail",
                      "clause résolutoire de l'article L. 145-41"],
        "visuals": ["table", "timeline"],
        "regime_gap": True,
    },
}


def _params_ordered(fam):
    """Params in template-usage order (insertion order of the dict)."""
    return list(fam["params"].keys())


def _render_family(fam, state, large=False, english=False):
    """Render the contract text for a state; return (text, filled_names)."""
    if english:
        text = FC_EN_BODY
        filled = set(FC_PARAMS.keys())
        return text, filled
    params = fam["params"]
    names = _params_ordered(fam)
    # partial: first half filled, second half blank (deterministic)
    cut = (len(names) + 1) // 2 if state == "partial" else (
        len(names) if state == "filled" else 0)
    filled = set()
    values = {}
    for i, name in enumerate(names):
        p = params[name]
        if i < cut:
            values[name] = p["v"]
            filled.add(name)
        else:
            values[name] = p["b"]
    # FC derived tranches (only when prix is filled)
    if "prix_tranche_1" in fam["body"]:
        if "prix" in filled:
            prix = int(fam["params"]["prix"]["v"].replace(" ", "").replace("\u202f", "").replace("\u00a0", ""))
            values["prix_tranche_1"] = f"{prix // 2:,}".replace(",", " ")
            values["prix_tranche_2"] = f"{int(prix * 0.3):,}".replace(",", " ")
            values["prix_tranche_3"] = f"{int(prix * 0.2):,}".replace(",", " ")
        else:
            values["prix_tranche_1"] = "[MONTANT TRANCHE 1]"
            values["prix_tranche_2"] = "[MONTANT TRANCHE 2]"
            values["prix_tranche_3"] = "[MONTANT TRANCHE 3]"
    text = fam["body"].format(**values)
    if large and fam.get("large_annex"):
        text = text + fam["large_annex"]
    return text, filled


def _facts_for(fam, filled):
    out = []
    for name in filled:
        p = fam["params"].get(name, {})
        for f in p.get("facts", []):
            out.append(dict(f))
    return out


def _figures_for(fam, filled, large=False):
    kinds = {"amounts": [], "dates": [], "durations": []}
    for name in filled:
        p = fam["params"].get(name, {})
        for k, vals in (p.get("figures") or {}).items():
            kinds.setdefault(k, []).extend(vals)
    return kinds


def _chips_for(fam, filled, english=False):
    if english:
        return list(FC_EN_CHIPS)
    chips = list(fam["chips"])
    for name in filled:
        chips.extend(fam["params"][name].get("chips", []))
    # dedupe, preserve order
    seen, out = set(), []
    for c in chips:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _ref_dicts(pairs):
    return [{"code": c, "article": a} for c, a in pairs]


def build_case(cid, fam_key, state, pathology="clean", large=False,
               english=False, out_format=None):
    fam = FAMILIES[fam_key]
    text, filled = _render_family(fam, state, large=large, english=english)
    if english:
        facts = list(FC_EN_FACTS)
        figures = {
            "amounts": ["450,000", "225,000", "135,000", "90,000", "60,000",
                        "500", "50,000", "250,000", "10,000"],
            "dates": ["15 March 2026", "15 June 2026", "15 December 2026"],
            "durations": ["two (2) years", "two (2) months",
                          "fifty (50) kilometres"],
        }
        title = "BUSINESS ASSET SALE AND PURCHASE AGREEMENT"
        lang = "en"
        governing, related = [], []
        # English contract against a French corpus: thin grounding is the
        # expected honest outcome, so recall is not the metric there.
    else:
        facts = _facts_for(fam, filled)
        figures = _figures_for(fam, filled, large=large)
        if fam_key == "fc" and "prix" in filled:
            # escrow tranches are derived from the prix in the rendered body
            facts.extend([dict(f) for f in FC_TRANCHE_FACTS])
        if fam_key == "fc" and large:
            facts.extend([dict(f) for f in FC_LARGE_FACTS])
        title = fam["title"]
        lang = "fr"
        governing = _ref_dicts(fam["primary"])
        related = _ref_dicts(fam["related"])
    text = PATHOLOGIES[pathology](text)

    # A labeled fact only counts if it SURVIVES the pathology: a line cut at
    # the right margin (truncated) or an encoding-mangled character
    # (mojibake) legitimately destroys the fact — the pipeline cannot
    # honestly recover what the source no longer shows. Dropped facts are
    # recorded in notes (the degradation itself is the measurement).
    from evals.matchers import value_present
    surviving, dropped = [], []
    for f in facts:
        if any(value_present(text, v) for v in f["any"]):
            surviving.append(f)
        else:
            dropped.append(f["desc"])
    facts = surviving
    for kind, vals in figures.items():
        figures[kind] = [v for v in vals if value_present(text, v)]
    notes = ""
    if dropped:
        notes = (f"faits non exiges (detruits par la pathologie "
                 f"'{pathology}'): " + "; ".join(dropped))

    placeholders = len(re.findall(r"\[[^\]\n]{1,40}\]", text))
    expected_flag = state in ("blank",) and placeholders >= 10
    case = {
        "id": cid,
        "mode": "contract",
        "origin": "synthetic",
        "family": fam["family"],
        "state": state,
        "pathology": pathology,
        "language": lang,
        "size_hint": "large" if large else ("small" if len(text) < 3000 else "medium"),
        "input_text": text,
        "expected_title": title,
        "required_risk_chips": _chips_for(fam, filled, english=english),
        "forbidden_hallucinations": fam["forbidden"],
        "expected_visual_types": fam["visuals"],
        "governing_articles": governing,
        "related_articles": related,
        "required_claims": facts,
        "forbidden_claims": [],
        "figures": figures,
        "expected_template_placeholders": expected_flag,
        "expected_regime_gap": bool(fam.get("regime_gap")),
        "notes": notes,
    }
    if state == "blank" and not english:
        # The concrete values must NOT surface anywhere in the analysis.
        # Boundary-aware presence check first: a value that collides with a
        # structural number in the template itself (an article number, a
        # postal code) cannot be forbidden — dropped and recorded.
        from evals.matchers import value_present
        blanks, skipped = [], []
        for name, p in fam["params"].items():
            if p.get("v") and re.fullmatch(r"[\d\s,.]+", p["v"]):
                variants = [p["v"]]
                canon = p["v"].replace(" ", "").replace("\u202f", "")
                if canon and canon != p["v"]:
                    variants.append(canon)
                if any(value_present(text, v) for v in variants):
                    skipped.append(name)
                    continue
                blanks.append({"desc": f"valeur {name} absente du modèle",
                               "any": variants})
        case["forbidden_claims"] = blanks[:8]
        if skipped:
            case["notes"] = (case["notes"] + "; " if case["notes"] else "") + (
                f"valeurs non interdites (collision numérique dans le modèle): "
                f"{', '.join(skipped)}")
    return case, placeholders


# ────────────────────────────────────────────────────────────────────────────
# Légifrance anchors — real paper via the OpenLegi MCP gateway
# (scripts/fetch_legifrance_anchor.py writes evals/golden_dataset/anchors/)
# ────────────────────────────────────────────────────────────────────────────

ANCHOR_DIR = ROOT / "evals" / "golden_dataset" / "anchors"

_ANCHOR_SECTIONS = [
    "I. Désignation des parties", "II. Objet du contrat",
    "III. Date de prise d'effet et durée du contrat",
    "IV. Conditions financières", "V. Travaux", "VI. Garanties",
    "VII. Le cas échéant, Clause de solidarité",
    "VIII. Le cas échéant, Clause résolutoire",
    "IX. Le cas échéant, Honoraires de location",
    "X. Autres conditions particulières",
]


def _format_anchor_body(body: str) -> str:
    """Re-flow the MCP's flattened single-line article text into a
    document-like layout (title line, subtitle, sections) — the shape a PDF
    extraction of the real contrat type would produce."""
    i = body.find("(Soumis")
    if i == -1:
        return body
    title = body[:i].strip()
    rest = body[i:]
    j = rest.find(")")
    subtitle, rest = rest[:j + 1].strip(), rest[j + 1:]
    idxs = sorted((rest.find(s), s) for s in _ANCHOR_SECTIONS if rest.find(s) != -1)
    parts, pos = [], 0
    for k, sec in idxs:
        parts.append(rest[pos:k].strip())
        pos = k
    parts.append(rest[pos:].strip())
    # Break each flattened section at its (known) header title so the real
    # contrat type carries line-anchored clause headers — the shape the PDF
    # has and the P2a clause segmenter needs.
    _KNOWN_TITLES = [
        "Désignation des parties", "Objet du contrat",
        "Date de prise d'effet et durée du contrat",
        "Conditions financières", "Travaux", "Garanties",
        "Le cas échéant, Clause de solidarité",
        "Le cas échéant, Clause résolutoire",
        "Le cas échéant, Honoraires de location",
        "Autres conditions particulières",
    ]
    fixed = []
    for part in parts:
        for t in _KNOWN_TITLES:
            i = part.find(t)
            if i != -1:
                j = i + len(t)
                part = part[:j] + "\n" + part[j:].lstrip()
                break
        fixed.append(part)
    parts = fixed
    intro = parts[0] if parts else ""
    for marker in ("Champ du contrat type :",
                   "Modalités d'application du contrat type :",
                   "Le contrat type de location ou de colocation contient les éléments suivants :"):
        intro = intro.replace(marker, "\n\n" + marker)
    lines = [title, subtitle, "", intro.strip()]
    for p in parts[1:]:
        lines += ["", p]
    return "\n".join(lines)


def build_anchor_case():
    """The official contrat type (bail nu) as a REAL blank-template anchor."""
    path = ANCHOR_DIR / "contrat_type_bail_nu.txt"
    if not path.exists():
        return None
    body = path.read_text(encoding="utf-8")
    text = _format_anchor_body(body)
    placeholders = len(re.findall(r"\[[^\]\n]{1,40}\]", text))
    meta = {}
    mpath = ANCHOR_DIR / "contrat_type_bail_nu.json"
    if mpath.exists():
        meta = json.loads(mpath.read_text(encoding="utf-8"))
    case = {
        "id": "lgf_cns_01",
        "mode": "contract",
        "origin": "legifrance",
        "family": "bail_habitation",
        "state": "blank",
        "pathology": "clean",
        "language": "fr",
        "size_hint": "medium",
        "input_text": text,
        "expected_title": "CONTRAT TYPE DE LOCATION OU DE COLOCATION DE LOGEMENT NU",
        "required_risk_chips": ["loyer", "dépôt de garantie", "charges",
                                "résiliation", "travaux"],
        "forbidden_hallucinations": ["earn-out", "cession de titres",
                                     "bail commercial", "cession du droit au bail"],
        "expected_visual_types": ["table", "timeline"],
        "governing_articles": [],
        "related_articles": [{"code": "Code civil", "article": "1709"}],
        "required_claims": [
            {"desc": "le document est un contrat type (modèle réglementé)",
             "any": ["contrat type"]},
            {"desc": "logement constituant la résidence principale du preneur",
             "any": ["résidence principale"]},
            {"desc": "champ colocation",
             "any": ["colocation"]},
            {"desc": "régime loi du 6 juillet 1989",
             "any": ["loi du 6 juillet 1989", "89-462", "1989"]},
            {"desc": "dépôt de garantie (section garanties)",
             "any": ["dépôt de garantie"]},
            {"desc": "clause résolutoire (facultative)",
             "any": ["clause résolutoire"]},
        ],
        "forbidden_claims": [],
        "figures": {"amounts": [], "dates": [], "durations": []},
        "expected_template_placeholders": placeholders >= 10,
        "expected_regime_gap": True,
        "notes": (f"Ancre réelle — annexe 1 du décret 2015-587 via OpenLegi MCP "
                  f"({meta.get('article_id', '')}, version {meta.get('version', '')}, "
                  f"état {meta.get('etat', '')}) ; {meta.get('legifrance_url', '')}"),
    }
    return case, placeholders


# ────────────────────────────────────────────────────────────────────────────
# The case matrix (~30): densest cells of families × states × pathologies
# ────────────────────────────────────────────────────────────────────────────

MATRIX = [
    # id, family, state, pathology, large, english
    ("fc_02",  "fc",   "filled",   "clean",     False, False),
    ("fc_03",  "fc",   "filled",   "mojibake",  False, False),
    ("fc_04",  "fc",   "blank",    "clean",     False, False),
    ("fc_05",  "fc",   "partial",  "clean",     False, False),
    ("fc_06",  "fc",   "filled",   "clean",     True,  False),
    ("fc_07",  "fc",   "filled",   "truncated", False, False),
    ("fc_en",  "fc",   "filled",   "clean",     False, True),
    ("tit_02", "tit",  "filled",   "clean",     False, False),
    ("tit_03", "tit",  "partial",  "clean",     False, False),
    ("bail_02", "bail", "filled",  "clean",     False, False),
    ("bail_03", "bail", "blank",   "clean",     False, False),
    ("bail_04", "bail", "filled",  "ocr",       False, False),
    ("bail_05", "bail", "partial", "clean",     False, False),
    ("bail_06", "bail", "filled",  "clean",     True,  False),
    ("nda_02", "nda",  "filled",   "clean",     False, False),
    ("nda_03", "nda",  "filled",   "truncated", False, False),
    ("nda_04", "nda",  "filled",   "mojibake",  False, False),
    ("nda_05", "nda",  "blank",    "clean",     False, False),
    ("saas_02", "saas", "filled",  "clean",     False, False),
    ("saas_03", "saas", "filled",  "truncated", False, False),
    ("saas_04", "saas", "partial", "clean",     False, False),
    ("dist_02", "dist", "filled",  "clean",     False, False),
    ("dist_03", "dist", "filled",  "mojibake",  False, False),
    ("dist_04", "dist", "partial", "clean",     False, False),
    ("avt_02", "avt",  "filled",   "ocr",       False, False),
    ("avt_03", "avt",  "filled",   "clean",     False, False),
    ("avt_04", "avt",  "blank",    "clean",     False, False),
    ("ctn_02", "ctn",  "filled",   "clean",     False, False),
    ("ctn_03", "ctn",  "filled",   "ocr",       False, False),
    ("trv_01", "trv",  "filled",   "clean",     False, False),
    ("cns_01", "cns",  "filled",   "clean",     False, False),
]


def verify_case(case, corpus_idx, existing_ids):
    """Self-check every ground-truth claim about the source text."""
    from evals.matchers import value_present, norm
    problems = []
    if case["id"] in existing_ids:
        problems.append(f"id collision with existing dataset: {case['id']}")
    text = case["input_text"]
    low = norm(text)
    for ref in case["governing_articles"] + case["related_articles"]:
        if ref_key(ref) not in corpus_idx:
            problems.append(f"{case['id']}: ref absent du corpus: {ref}")
    for f in case["required_claims"]:
        if not any(value_present(text, v) for v in f["any"]):
            problems.append(f"{case['id']}: fait absent du source: {f['desc']}")
    for kind, vals in case["figures"].items():
        for v in vals:
            if not value_present(text, v):
                problems.append(f"{case['id']}: figure absente du source ({kind}): {v}")
    for f in case["forbidden_claims"]:
        if any(value_present(text, v) for v in f["any"]):
            problems.append(f"{case['id']}: valeur concrète présente dans un modèle vierge: {f['desc']}")
    n_placeholders = len(re.findall(r"\[[^\]\n]{1,40}\]", text))
    if case["expected_template_placeholders"] and n_placeholders < 10:
        problems.append(f"{case['id']}: blank mais {n_placeholders} placeholders (<10, flag manquant)")
    if not case["expected_template_placeholders"] and n_placeholders >= 10:
        problems.append(f"{case['id']}: {n_placeholders} placeholders (>=10) mais flag non attendu")
    for fh in case["forbidden_hallucinations"]:
        if norm(fh) in low:
            problems.append(f"{case['id']}: forbidden_hallucination présent dans le source: {fh}")
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(ROOT / "evals" / "golden_dataset" / "dataset_v2.jsonl"))
    args = ap.parse_args()

    corpus_idx = load_corpus_index()
    existing_ids = set()
    orig = ROOT / "evals" / "golden_dataset" / "dataset.jsonl"
    if orig.exists():
        with open(orig, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    existing_ids.add(json.loads(line)["id"])

    cases, all_problems = [], []
    for cid, fam_key, state, pathology, large, english in MATRIX:
        case, nph = build_case(cid, fam_key, state, pathology, large, english)
        problems = verify_case(case, corpus_idx, existing_ids)
        all_problems.extend(problems)
        cases.append(case)

    anchor = build_anchor_case()
    if anchor:
        case, nph = anchor
        all_problems.extend(verify_case(case, corpus_idx, existing_ids))
        cases.append(case)
        print(f"anchor: {case['id']} — annexe 1 décret 2015-587 (réel, {nph} champs)")
    else:
        print("anchor: MISSING — run scripts/fetch_legifrance_anchor.py first "
              "(OpenLegi MCP gateway + OPENLEGI_TOKEN are configured).")

    if all_problems:
        print("VERIFY FAIL — the generator's ground truth is inconsistent:")
        for p in all_problems:
            print("  ✗", p)
        return 1

    out = Path(args.out)
    with open(out, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    # Coverage summary
    fams = {}
    for c in cases:
        fams.setdefault(c["family"], []).append(c["id"])
    print(f"OK — {len(cases)} cases → {out}")
    print(f"\nCoverage by family ({len(fams)}):")
    for fam, ids in fams.items():
        print(f"  {fam:26s} {len(ids):2d}  {' '.join(ids)}")
    states = {c["state"] for c in cases}
    paths = {c["pathology"] for c in cases}
    langs = {c["language"] for c in cases}
    print(f"\nstates={sorted(states)}  pathologies={sorted(paths)}  languages={sorted(langs)}")
    gaps = [c["id"] for c in cases if c["expected_regime_gap"]]
    print(f"regime-gap cases (out-of-corpus regimes): {gaps}")
    blanks = [c["id"] for c in cases if c["expected_template_placeholders"]]
    print(f"blank-template cases (must be flagged): {blanks}")
    n = sum(len(c["required_claims"]) for c in cases)
    g = sum(len(c["governing_articles"]) for c in cases)
    print(f"labeled facts: {n} | primary governing refs: {g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())