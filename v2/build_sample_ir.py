"""Build a verified ContractIR sample from the Swiss advisory mandate fixture."""

from __future__ import annotations

import json
from pathlib import Path

from v2.corpus import SwissCorpusDB
from v2.ingest import ingest_text
from v2.schema import (
    AuditRecord,
    ContractIR,
    DecisionGate,
    Evidence,
    MoneyTerm,
    Obligation,
    Party,
    RiskItem,
    SectionBrief,
    TimeTerm,
)
from v2.verify import parse_contract_clauses, verify_ir

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "contrats-test-fixtures"
FIXTURE = FIXTURES_DIR / "04-mandat-suisse-conseil-chf.txt"
OUT_JSON = ROOT / "v2" / "samples" / "mandat_suisse_ir.json"
PACTE_FIXTURE = FIXTURES_DIR / "05-pacte-actionnaires-suisse-modele-incomplet.txt"
PACTE_OUT_JSON = ROOT / "v2" / "samples" / "pacte_modele_ir.json"
DONNEES_FIXTURE = FIXTURES_DIR / "02-traitement-et-conservation-des-donnees.txt"
DONNEES_OUT_JSON = ROOT / "v2" / "samples" / "donnees_ch_ir.json"


def build_sample_ir() -> ContractIR:
    text = FIXTURE.read_text(encoding="utf-8")
    clauses = parse_contract_clauses(text)
    db = SwissCorpusDB()

    ir = ContractIR(
        doc_id="mandat-suisse-conseil-chf-01",
        language="fr",
        jurisdiction="CH",
        governing_law="Droit matériel suisse (CO art. 394–406 · LPD)",
        forum="For exclusif à Lausanne (Canton de Vaud)",
        title="Contrat de mandat de conseil et de déploiement numérique",
        reader_question=(
            "Comment le contrat encadre-t-il les honoraires (CHF 85'000.-), la recette "
            "du prototype, la sécurité des données (LPD) et la révocation en tout temps (art. 404 CO) ?"
        ),
        executive_answer=(
            "Mandat de droit suisse rémunéré CHF 85'000.- hors TVA en trois tranches (30 % / 40 % / 30 %), "
            "avec hébergement exclusif en Suisse (art. 9 LPD), annonce d'incident sous 24 heures (art. 24 LPD), "
            "responsabilité plafonnée aux honoraires sauf dol ou faute grave (art. 100 al. 1 CO) et révocation "
            "libre en tout temps sous réserve d'indemnisation en temps inopportun (art. 404 CO)."
        ),
        status="review_ready",
        parties=[
            Party(
                role="Mandant",
                legal_name="Léman Biotech SA",
                domicile="Lausanne",
                clause_id="C1",
                quote="Léman Biotech SA, sise à Lausanne, ci-après « le Mandant »",
            ),
            Party(
                role="Mandataire",
                legal_name="Helvetia Conseil Numérique Sàrl",
                domicile="Genève",
                clause_id="C1",
                quote="Helvetia Conseil Numérique Sàrl, sise à Genève, ci-après « le Mandataire »",
            ),
        ],
        clauses=clauses,
        money_terms=[
            MoneyTerm(
                label="Honoraires forfaitaires",
                amount_display="85 000 CHF",
                kind="amount",
                currency="CHF",
                tax_basis="hors TVA",
                note="3 tranches : 30 % · 40 % · 30 %",
                trigger="Signature, livraison prototype, acceptation finale",
                clause_id="C2",
                quote="Les honoraires forfaitaires s'élèvent à CHF 85'000.- hors TVA.",
            ),
            MoneyTerm(
                label="Acompte à la signature",
                amount_display="25 500 CHF",
                kind="amount",
                currency="CHF",
                tax_basis="hors TVA",
                note="30 % des honoraires",
                trigger="À la signature du mandat",
                clause_id="C2",
                quote="Un acompte de 30 % (CHF 25'500.- hors TVA) est versé à la signature",
            ),
            MoneyTerm(
                label="Peine conventionnelle",
                amount_display="5 %",
                kind="penalty",
                currency="%",
                tax_basis="des honoraires hors TVA",
                note="Retard > 15 jours ouvrables",
                trigger="Retard imputable au Mandataire dépassant 15 jours ouvrables",
                clause_id="C3",
                quote="une peine conventionnelle de 5 % des honoraires hors TVA s'applique, sous réserve de l'art. 163 CO.",
            ),
            MoneyTerm(
                label="Plafond de responsabilité",
                amount_display="85 000 CHF",
                kind="cap",
                currency="CHF",
                tax_basis="hors TVA",
                note="Sauf dol ou faute grave (art. 100 al. 1 CO)",
                trigger="Responsabilité contractuelle (art. 97 CO)",
                clause_id="C5",
                quote="plafonnée au montant total des honoraires perçus, soit CHF 85'000.- hors TVA, sauf dol ou faute grave conformément à l'art. 100 al. 1 CO.",
            ),
        ],
        time_terms=[
            TimeTerm(
                label="Livraison du prototype",
                value_display="20 jours ouvrables",
                kind="milestone",
                trigger_event="Remise des accès par le Mandant",
                note="Délai d'exécution initial",
                clause_id="C3",
                quote="Il remet le prototype dans les 20 jours ouvrables suivant la remise des accès par le Mandant.",
            ),
            TimeTerm(
                label="Réserves écrites (recette)",
                value_display="10 jours ouvrables",
                kind="deadline",
                trigger_event="Réception du prototype",
                note="Le silence ne vaut pas acceptation",
                clause_id="C3",
                quote="Le Mandant dispose de 10 jours ouvrables pour communiquer ses réserves écrites ; son silence ne vaut pas acceptation.",
            ),
            TimeTerm(
                label="Règlement du solde (30 %)",
                value_display="30 jours calendaires",
                kind="deadline",
                trigger_event="Acceptation écrite finale",
                note="Déclenche le dernier versement",
                clause_id="C2",
                quote="le solde de 30 % est payable dans les 30 jours calendaires suivant l'acceptation écrite finale.",
            ),
            TimeTerm(
                label="Annonce d'incident sécurité",
                value_display="24 heures",
                kind="deadline",
                trigger_event="Constatation d'une violation de données",
                note="Permet l'annonce au PFPDT (art. 24 LPD)",
                clause_id="C4",
                quote="Toute violation de la sécurité des données est annoncée au Mandant dans les 24 heures suivant sa constatation afin de permettre l'annonce au PFPDT (art. 24 LPD).",
            ),
            TimeTerm(
                label="Restitution / destruction",
                value_display="15 jours ouvrables",
                kind="deadline",
                trigger_event="Fin du mandat (date non fixée)",
                note="Selon instructions écrites + attestation",
                clause_id="C6",
                quote="Dans les 15 jours ouvrables suivant la fin du mandat, le Mandataire restitue ou détruit l'ensemble des données du Mandant selon ses instructions écrites et remet une attestation écrite.",
            ),
            TimeTerm(
                label="Durée de confidentialité",
                value_display="3 ans post-mandat",
                kind="duration",
                trigger_event="Fin effective du mandat",
                note="Durée d'engagement post-contractuelle",
                clause_id="C5",
                quote="pendant toute la durée du mandat et pendant 3 ans après sa fin.",
            ),
        ],
        decision_gates=[
            DecisionGate(
                title="Acceptation du prototype & déclenchement du solde",
                question="Le Mandant communique-t-il son acceptation écrite dans les 10 jours ouvrables ?",
                if_true="Acceptation écrite finale → solde de 30 % payable dans les 30 jours calendaires.",
                if_false="Réserves écrites → corrections requises avant clôture.",
                silence_rule="Le silence du Mandant ne vaut pas acceptation.",
                exception="Retard imputable > 15 jours ouvrables → peine conventionnelle de 5 % (art. 163 CO).",
                clause_id="C3",
                quote="Le Mandant dispose de 10 jours ouvrables pour communiquer ses réserves écrites ; son silence ne vaut pas acceptation.",
            ),
            DecisionGate(
                title="Révocation ou répudiation du mandat (art. 404 CO)",
                question="La révocation écrite intervient-elle en temps inopportun ?",
                if_true="Mandat résilié immédiatement, mais indemnisation obligatoire du dommage causé.",
                if_false="Fin du mandat sans indemnité ; restitution ou destruction des données sous 15 jours ouvrables.",
                silence_rule="Un écrit est requis pour la révocation comme pour le sort des données.",
                exception="Règle impérative du droit suisse : droit de révocation en tout temps (art. 404 al. 1 CO).",
                clause_id="C6",
                quote="Conformément à l'art. 404 CO, chacune des parties peut révoquer ou répudier le mandat en tout temps par écrit. Toutefois, la résiliation en temps inopportun oblige la partie qui résilie à indemniser l'autre du dommage causé.",
            ),
        ],
        obligations=[
            Obligation(
                actor="Mandant",
                topic="Paiement échelonné",
                action="Verser CHF 85'000.- hors TVA en trois tranches (30 % signature, 40 % prototype, 30 % solde).",
                deadline="Solde sous 30 jours calendaires après acceptation écrite",
                remedy_on_breach="Demeure du débiteur (CO) ; tout travail hors périmètre exige un avenant écrit.",
                clause_id="C2",
                quote="Les honoraires forfaitaires s'élèvent à CHF 85'000.- hors TVA.",
            ),
            Obligation(
                actor="Mandataire",
                topic="Diligence & livraison prototype",
                action="Exécuter le mandat avec diligence et fidélité et livrer le prototype du portail.",
                deadline="20 jours ouvrables dès remise des accès",
                remedy_on_breach="Peine conventionnelle de 5 % HT au-delà de 15 jours ouvrables de retard.",
                clause_id="C3",
                quote="Le Mandataire exécute le mandat avec diligence et fidélité conformément à l'art. 398 CO.",
                statutes=[Evidence(kind="statute", label="CO art. 398", code="CO", article="398")],
            ),
            Obligation(
                actor="Mandataire",
                topic="Sécurité & hébergement suisse (LPD)",
                action="Héberger exclusivement en Suisse, chiffrer les sauvegardes, journaliser les accès, gérer les habilitations.",
                deadline="Annonce de toute violation dans les 24 heures",
                remedy_on_breach="Responsabilité contractuelle (art. 97 CO) et obligations LPD / PFPDT.",
                clause_id="C4",
                quote="Les données hébergées restent exclusivement en Suisse. Le Mandataire agit comme sous-traitant au sens de l'art. 9 LPD",
                statutes=[
                    Evidence(kind="statute", label="LPD art. 9", code="LPD", article="9"),
                    Evidence(kind="statute", label="LPD art. 24", code="LPD", article="24"),
                ],
            ),
            Obligation(
                actor="Mandataire",
                topic="Confidentialité & plafond",
                action="Préserver la confidentialité de toute information non publique reçue du Mandant.",
                deadline="Durée du mandat + 3 ans",
                remedy_on_breach="Responsabilité plafonnée à CHF 85'000.- HT sauf dol ou faute grave.",
                clause_id="C5",
                quote="Chaque partie garde strictement confidentielles les informations non publiques reçues de l'autre pendant toute la durée du mandat et pendant 3 ans après sa fin.",
                statutes=[
                    Evidence(kind="statute", label="CO art. 97", code="CO", article="97"),
                    Evidence(kind="statute", label="CO art. 100", code="CO", article="100"),
                ],
            ),
            Obligation(
                actor="Mandataire",
                topic="Réversibilité en fin de mandat",
                action="Restituer ou détruire l'ensemble des données selon instructions écrites et remettre une attestation.",
                deadline="15 jours ouvrables après la fin du mandat",
                remedy_on_breach="Dommages-intérêts contractuels et violation LPD.",
                clause_id="C6",
                quote="Dans les 15 jours ouvrables suivant la fin du mandat, le Mandataire restitue ou détruit l'ensemble des données du Mandant selon ses instructions écrites et remet une attestation écrite.",
                statutes=[Evidence(kind="statute", label="CO art. 404", code="CO", article="404")],
            ),
        ],
        risks=[
            RiskItem(
                label="Révocation en tout temps (art. 404 CO)",
                severity="high",
                detail="Règle impérative suisse : fin immédiate possible, indemnité due uniquement si temps inopportun.",
                clause_id="C6",
            ),
            RiskItem(
                label="Plafond écarté en cas de faute grave",
                severity="high",
                detail="Plafond de CHF 85'000.- HT nul pour dol ou faute grave (art. 100 al. 1 CO).",
                clause_id="C5",
            ),
            RiskItem(
                label="Annonce violation données · 24 h",
                severity="high",
                detail="Fenêtre serrée pour permettre au Mandant d'annoncer au PFPDT (art. 24 LPD).",
                deadline="24 heures",
                clause_id="C4",
            ),
            RiskItem(
                label="Peine conventionnelle 5 %",
                severity="medium",
                detail="Applicable dès > 15 jours ouvrables de retard, réductible par le juge (art. 163 CO).",
                deadline="15 jours ouvrables",
                clause_id="C3",
            ),
        ],
        sections=[
            SectionBrief(
                id="S1",
                number=1,
                chapter="01 · Le cadre",
                title="Objet, droit suisse et for exclusif",
                summary=(
                    "Léman Biotech SA confie à Helvetia Conseil Numérique Sàrl la conception et la sécurisation "
                    "d'un portail de gouvernance documentaire. Le contrat est expressément régi par le droit "
                    "matériel suisse (CO art. 394–406 et LPD), avec for exclusif à Lausanne."
                ),
                key_points=[
                    "Qualification explicite de mandat (art. 394–406 CO)",
                    "Soumission à la nouvelle LPD (RS 235.1)",
                    "For juridique exclusif à Lausanne (Vaud)",
                ],
                clause_ids=["C1"],
                statutes=[Evidence(kind="statute", label="CO art. 394", code="CO", article="394")],
            ),
            SectionBrief(
                id="S2",
                number=2,
                chapter="01 · Le cadre",
                title="Honoraires forfaitaires et échéancier (CHF 85'000.-)",
                summary=(
                    "Forfait de CHF 85'000.- hors TVA réglé en trois tranches : 30 % (CHF 25'500.-) à la signature, "
                    "40 % à la livraison du prototype et 30 % dans les 30 jours calendaires suivant l'acceptation "
                    "écrite finale. Aucun dépassement sans avenant signé."
                ),
                key_points=[
                    "Forfait CHF 85'000.- hors TVA (30 % / 40 % / 30 %)",
                    "Solde déclenché uniquement par acceptation écrite finale",
                    "Avenant écrit obligatoire hors périmètre",
                ],
                clause_ids=["C2"],
            ),
            SectionBrief(
                id="S3",
                number=3,
                chapter="02 · Exécution & sécurité",
                title="Livraison, recette et peine conventionnelle",
                summary=(
                    "Le Mandataire exécute avec diligence (art. 398 CO) et livre le prototype sous 20 jours ouvrables "
                    "dès remise des accès. Le Mandant dispose de 10 jours ouvrables pour formuler ses réserves ; "
                    "son silence ne vaut pas acceptation. Retard > 15 jours ouvrables : peine de 5 % HT."
                ),
                key_points=[
                    "Livraison : 20 jours ouvrables dès accès",
                    "Recette : 10 jours ouvrables · silence ≠ acceptation",
                    "Peine conventionnelle : 5 % HT si retard > 15 j. ouvrables",
                ],
                clause_ids=["C3"],
                statutes=[
                    Evidence(kind="statute", label="CO art. 398", code="CO", article="398"),
                    Evidence(kind="statute", label="CO art. 163", code="CO", article="163"),
                ],
            ),
            SectionBrief(
                id="S4",
                number=4,
                chapter="02 · Exécution & sécurité",
                title="Sous-traitance et sécurité des données (LPD)",
                summary=(
                    "Hébergement exclusivement en Suisse. Le Mandataire intervient comme sous-traitant (art. 9 LPD) "
                    "avec chiffrement des sauvegardes, journalisation des accès et gestion nominative des habilitations "
                    "(art. 8 LPD). Toute violation est signalée dans les 24 heures (art. 24 LPD)."
                ),
                key_points=[
                    "Hébergement 100 % en Suisse (aucun transfert étranger)",
                    "Mesures techniques & organisationnelles (art. 8–9 LPD)",
                    "Notification de violation sous 24 h (PFPDT art. 24 LPD)",
                ],
                clause_ids=["C4"],
                statutes=[
                    Evidence(kind="statute", label="LPD art. 9", code="LPD", article="9"),
                    Evidence(kind="statute", label="LPD art. 24", code="LPD", article="24"),
                ],
            ),
            SectionBrief(
                id="S5",
                number=5,
                chapter="03 · Responsabilité & sortie",
                title="Confidentialité et plafond de responsabilité",
                summary=(
                    "Confidentialité réciproque pendant le mandat puis 3 ans après sa fin. La responsabilité "
                    "contractuelle du Mandataire (art. 97 CO) est plafonnée aux honoraires perçus (CHF 85'000.- HT), "
                    "réserve impérative faite du dol ou de la faute grave (art. 100 al. 1 CO)."
                ),
                key_points=[
                    "Confidentialité : durée du mandat + 3 ans",
                    "Plafond : CHF 85'000.- hors TVA",
                    "Exclusions impératives : dol et faute grave (art. 100 CO)",
                ],
                clause_ids=["C5"],
                statutes=[
                    Evidence(kind="statute", label="CO art. 97", code="CO", article="97"),
                    Evidence(kind="statute", label="CO art. 100", code="CO", article="100"),
                ],
            ),
            SectionBrief(
                id="S6",
                number=6,
                chapter="03 · Responsabilité & sortie",
                title="Révocation en tout temps et réversibilité",
                summary=(
                    "Conformément à l'art. 404 CO, chaque partie peut révoquer ou répudier le mandat en tout temps "
                    "par écrit, la résiliation en temps inopportun ouvrant droit à indemnisation. Dans les 15 jours "
                    "ouvrables suivant la fin, le Mandataire restitue ou détruit les données avec attestation écrite."
                ),
                key_points=[
                    "Révocation / répudiation en tout temps (art. 404 CO)",
                    "Indemnisation uniquement si temps inopportun",
                    "Restitution ou destruction + attestation sous 15 j. ouvrables",
                ],
                clause_ids=["C6"],
                statutes=[Evidence(kind="statute", label="CO art. 404", code="CO", article="404")],
            ),
        ],
        statutes=[
            Evidence(kind="statute", label="CO art. 394", code="CO", article="394"),
            Evidence(kind="statute", label="CO art. 398", code="CO", article="398"),
            Evidence(kind="statute", label="CO art. 404", code="CO", article="404"),
            Evidence(kind="statute", label="CO art. 97", code="CO", article="97"),
            Evidence(kind="statute", label="CO art. 100", code="CO", article="100"),
            Evidence(kind="statute", label="CO art. 163", code="CO", article="163"),
            Evidence(kind="statute", label="LPD art. 9", code="LPD", article="9"),
            Evidence(kind="statute", label="LPD art. 24", code="LPD", article="24"),
        ],
        unresolved_notes=[
            "Date de remise des accès et date de fin du mandat non fixées dans le texte : le calendrier exact dépend de l'entrée en vigueur effective.",
            "Le montant d'indemnisation en cas de révocation en temps inopportun (art. 404 al. 2 CO) n'est pas forfaitisé.",
        ],
        audit=AuditRecord(
            model="gemma4:31b-cloud",
            execution_mode="replay",
            jurisdiction="CH",
            corpus_version="Fedlex CH (CO 2026-10-01 · LPD 2025-07-07)",
        ),
    )

    ir = verify_ir(ir, contract_text=text, db=db)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(ir.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    return ir


def build_pacte_modele_ir() -> ContractIR:
    text = PACTE_FIXTURE.read_text(encoding="utf-8")
    ing = ingest_text(text, filename=PACTE_FIXTURE.name)
    db = SwissCorpusDB()

    ir = ContractIR(
        doc_id="pacte-actionnaires-modele-ch-02",
        language="fr",
        jurisdiction="CH",
        governing_law="Droit suisse (Code des obligations · CO art. 685b, 100, 163)",
        forum="Tribunaux compétents du canton de Vaud (siège de Lausanne)",
        title="Convention d'actionnaires et de cession d'actions (modèle incomplet)",
        reader_question=(
            "Quels champs essentiels manquent avant signature, et quels engagements chiffrés "
            "sont déjà fixés (préemption 30 j., clause pénale CHF 50'000.-, non-concurrence 24 mois) ?"
        ),
        executive_answer=(
            "Modèle non signable en l'état comportant 13 champs [PLACEHOLDER] à compléter (identité des trois parties, "
            "nombre et valeur des actions, prix de cession, date de clôture, plafond de garantie). Les délais de "
            "préemption (30 jours calendaires), l'interdiction de concurrence (24 mois en Suisse romande) et la "
            "peine conventionnelle (CHF 50'000.-, art. 163 al. 3 CO) sont déjà arrêtés."
        ),
        status="draft_template",
        template_placeholders=ing.template_placeholders,
        parties=[
            Party(
                role="Cédant",
                legal_name="[NOM DU CÉDANT]",
                domicile="[ADRESSE]",
                clause_id="",
                quote="Entre [NOM DU CÉDANT], domicilié à [ADRESSE], ci-après « le Cédant »",
            ),
            Party(
                role="Investisseur",
                legal_name="[NOM DE L'INVESTISSEUR]",
                domicile="[ADRESSE]",
                clause_id="",
                quote="et [NOM DE L'INVESTISSEUR], sis à [ADRESSE], ci-après « l'Investisseur »",
            ),
            Party(
                role="Société",
                legal_name="[NOM DE LA SOCIÉTÉ] SA",
                domicile="Lausanne (Canton de Vaud)",
                clause_id="",
                quote="en présence de [NOM DE LA SOCIÉTÉ] SA, société anonyme de droit suisse sise à Lausanne, ci-après « la Société »",
            ),
        ],
        clauses=ing.clauses,
        money_terms=[
            MoneyTerm(
                label="Peine conventionnelle (par infraction)",
                amount_display="50 000 CHF",
                kind="penalty",
                currency="CHF",
                note="Réductible par le juge (art. 163 al. 3 CO)",
                trigger="Violation de la prohibition de faire concurrence",
                clause_id="C4",
                quote="une peine conventionnelle de CHF 50'000.- est due par infraction, sous réserve du pouvoir de réduction du juge (art. 163 al. 3 CO).",
            ),
        ],
        time_terms=[
            TimeTerm(
                label="Clôture et paiement du prix",
                value_display="[DATE DE CLÔTURE]",
                kind="milestone",
                trigger_event="Date de clôture non complétée",
                note="Champ [DATE DE CLÔTURE] manquant",
                resolved=False,
                clause_id="C1",
                quote="payable au plus tard le [DATE DE CLÔTURE].",
            ),
            TimeTerm(
                label="Droit de préemption des actionnaires",
                value_display="30 jours calendaires",
                kind="deadline",
                trigger_event="Notification écrite du projet de cession",
                note="Préalable à toute cession à un tiers",
                resolved=True,
                clause_id="C2",
                quote="les autres actionnaires disposent d'un droit de préemption exerçable dans un délai de 30 jours calendaires dès la notification écrite.",
            ),
            TimeTerm(
                label="Délai de réclamation (garantie)",
                value_display="[DURÉE DE GARANTIE] mois",
                kind="deadline",
                trigger_event="Clôture — durée laissée entre crochets",
                note="Notification écrite obligatoire",
                resolved=False,
                clause_id="C3",
                quote="Toute réclamation doit être notifiée par écrit dans un délai de [DURÉE DE GARANTIE] mois.",
            ),
            TimeTerm(
                label="Prohibition de faire concurrence",
                value_display="24 mois",
                kind="duration",
                trigger_event="À compter de la date de clôture",
                note="Périmètre : Suisse romande",
                resolved=True,
                clause_id="C4",
                quote="Le Cédant s'engage à ne pas exercer d'activité concurrente en Suisse romande pendant 24 mois dès la date de clôture.",
            ),
        ],
        decision_gates=[],
        obligations=[
            Obligation(
                actor="Cédant",
                topic="Garantie des déclarations (Annexe A)",
                action="Garantir l'exactitude des déclarations d'actif et supporter les réclamations jusqu'au plafond convenu.",
                deadline="[DURÉE DE GARANTIE] mois dès clôture",
                remedy_on_breach="Responsabilité plafonnée à CHF [PLAFOND CHF], sauf dol ou faute grave (art. 100 al. 1 CO).",
                clause_id="C3",
                quote="Le Cédant garantit l'exactitude des déclarations figurant en Annexe A à la date du [DATE DE CLÔTURE].",
                statutes=[Evidence(kind="statute", label="CO art. 100", code="CO", article="100")],
            ),
            Obligation(
                actor="Société",
                topic="Agrément du conseil d'administration",
                action="Soumettre tout transfert d'actions nominatives liées à l'approbation préalable du conseil d'administration.",
                deadline="Avant inscription au registre des actions",
                remedy_on_breach="Refus de transfert (art. 685b CO) et exercice du droit de préemption.",
                clause_id="C2",
                quote="Conformément à l'art. 685b CO et aux statuts de la Société, tout transfert d'actions nominatives liées requiert l'approbation du conseil d'administration.",
                statutes=[Evidence(kind="statute", label="CO art. 685b", code="CO", article="685b")],
            ),
            Obligation(
                actor="Cédant",
                topic="Clause de non-concurrence (Suisse romande)",
                action="S'abstenir de toute activité concurrente en Suisse romande.",
                deadline="24 mois dès la date de clôture",
                remedy_on_breach="Peine conventionnelle de CHF 50'000.- par infraction (art. 163 al. 3 CO).",
                clause_id="C4",
                quote="En cas de violation, une peine conventionnelle de CHF 50'000.- est due par infraction, sous réserve du pouvoir de réduction du juge (art. 163 al. 3 CO).",
                statutes=[Evidence(kind="statute", label="CO art. 163", code="CO", article="163")],
            ),
        ],
        risks=[
            RiskItem(
                label="13 champs vides — modèle non signable",
                severity="high",
                detail="Identités, prix total, nombre d'actions, date de clôture, durée et plafond de garantie sont à compléter.",
                clause_id="C1",
            ),
            RiskItem(
                label="Peine conventionnelle CHF 50'000.- réductible",
                severity="medium",
                detail="Le juge suisse peut réduire toute peine jugée excessive (art. 163 al. 3 CO impératif).",
                clause_id="C4",
            ),
        ],
        sections=[
            SectionBrief(
                id="S1",
                number=1,
                chapter="01 · Cession & agrément",
                title="Cession d'actions (champs financiers incomplets)",
                summary="Cession d'un bloc d'actions nominatives à l'Investisseur ; nombre, valeur nominale, pourcentage, prix total et date de clôture restent entre crochets.",
                key_points=[
                    "Champs [NOMBRE], [VALEUR NOMINALE], [MONTANT TOTAL] à compléter",
                    "Clôture subordonnée à la fixation de [DATE DE CLÔTURE]",
                ],
                clause_ids=["C1"],
            ),
            SectionBrief(
                id="S2",
                number=2,
                chapter="01 · Cession & agrément",
                title="Transmissibilité restreinte et préemption (30 j.)",
                summary="Les transferts d'actions nominatives liées requièrent l'accord du conseil d'administration (art. 685b CO), et les actionnaires disposent d'un droit de préemption sous 30 jours calendaires.",
                key_points=[
                    "Approbation statutaire du conseil d'administration (art. 685b CO)",
                    "Préemption exerçable sous 30 jours calendaires",
                ],
                clause_ids=["C2"],
                statutes=[Evidence(kind="statute", label="CO art. 685b", code="CO", article="685b")],
            ),
            SectionBrief(
                id="S3",
                number=3,
                chapter="02 · Garanties & non-concurrence",
                title="Garantie d'actif, plafond et dol / faute grave",
                summary="Garantie sur les déclarations de l'Annexe A avec durée [DURÉE DE GARANTIE] et plafond CHF [PLAFOND CHF] à renseigner ; le dol et la faute grave demeurent exclus du plafond (art. 100 al. 1 CO).",
                key_points=[
                    "Annexe A à joindre et champs de garantie à compléter",
                    "Plafond inapplicable au dol ou à la faute grave (art. 100 al. 1 CO)",
                ],
                clause_ids=["C3"],
                statutes=[Evidence(kind="statute", label="CO art. 100", code="CO", article="100")],
            ),
            SectionBrief(
                id="S4",
                number=4,
                chapter="02 · Garanties & non-concurrence",
                title="Non-concurrence (24 mois) et peine de CHF 50'000.-",
                summary="Interdiction de concurrence en Suisse romande durant 24 mois dès la clôture, sanctionnée par CHF 50'000.- par infraction sous réserve du contrôle judiciaire (art. 163 al. 3 CO).",
                key_points=[
                    "Durée 24 mois en Suisse romande",
                    "Peine conventionnelle de CHF 50'000.- par violation",
                ],
                clause_ids=["C4", "C5"],
                statutes=[Evidence(kind="statute", label="CO art. 163", code="CO", article="163")],
            ),
        ],
        statutes=[
            Evidence(kind="statute", label="CO art. 685b", code="CO", article="685b"),
            Evidence(kind="statute", label="CO art. 100", code="CO", article="100"),
            Evidence(kind="statute", label="CO art. 163", code="CO", article="163"),
        ],
        unresolved_notes=ing.warnings + [
            "Annexe A mentionnée à l'art. 3 absente du texte source.",
            "Montant du plafond de garantie [PLAFOND CHF] et durée [DURÉE DE GARANTIE] mois non renseignés.",
        ],
        audit=AuditRecord(
            model="replay-verified",
            execution_mode="replay",
            jurisdiction="CH",
            corpus_version="Fedlex CH SQLite",
        ),
    )

    ir = verify_ir(ir, contract_text=text, db=db)
    PACTE_OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    PACTE_OUT_JSON.write_text(
        json.dumps(ir.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return ir


def build_donnees_contract_only_ir() -> ContractIR:
    text = DONNEES_FIXTURE.read_text(encoding="utf-8")
    ing = ingest_text(text, filename=DONNEES_FIXTURE.name)

    ir = ContractIR(
        doc_id="sous-traitance-donnees-eur-03",
        language="fr",
        jurisdiction="CONTRACT_ONLY",
        governing_law="",
        forum="",
        title="Contrat de sous-traitance et de conservation des données",
        reader_question=(
            "Quelles mesures de sécurité cumulatives, quels délais de conservation (3 ans post-fin) "
            "et quelles options de sortie encadrent les données d'assistance facturées 950 € HT/mois ?"
        ),
        executive_answer=(
            "Contrat de sous-traitance (950 € HT/mois du 1er février 2027 au 31 janvier 2028) imposant "
            "quatre garanties cumulatives de sécurité sans ordre imposé, une alerte sous 24 heures en cas "
            "d'incident, une conservation de 3 ans après la fin effective et un choix exclusif du Client "
            "30 jours calendaires avant échéance — sans aucune opération par défaut."
        ),
        status="review_ready",
        parties=[
            Party(
                role="Client",
                legal_name="Lanterne Services",
                clause_id="",
                quote="Entre Lanterne Services, ci-après « le Client »",
            ),
            Party(
                role="Sous-traitant",
                legal_name="Orbite Archives",
                clause_id="",
                quote="et Orbite Archives, ci-après « le Sous-traitant »",
            ),
        ],
        clauses=ing.clauses,
        money_terms=[
            MoneyTerm(
                label="Redevance mensuelle",
                amount_display="950 EUR",
                kind="amount",
                currency="EUR",
                tax_basis="HT",
                note="Tarif mensuel d'hébergement et restauration",
                trigger="Période du 1er février 2027 au 31 janvier 2028",
                clause_id="C5",
                quote="Le prix est de 950 € HT par mois.",
            )
        ],
        time_terms=[
            TimeTerm(
                label="Notification d'incident",
                value_display="24 heures",
                kind="deadline",
                trigger_event="Constatation d'un incident affectant les données",
                note="Compléments transmis au fur et à mesure",
                resolved=True,
                clause_id="C4",
                quote="Le Sous-traitant informe le Client dans les vingt-quatre heures suivant la constatation d’un incident qui affecte les données.",
            ),
            TimeTerm(
                label="Conservation post-contractuelle",
                value_display="3 ans post-fin",
                kind="duration",
                trigger_event="Date de fin effective (inclut prolongations)",
                note="Les 4 garanties de sécurité restent actives",
                resolved=True,
                clause_id="C6",
                quote="le Sous-traitant conserve les données pendant le contrat, puis durant trois ans après sa date de fin effective.",
            ),
            TimeTerm(
                label="Choix du sort final",
                value_display="30 jours calendaires",
                kind="deadline",
                trigger_event="Avant l'expiration de la période de conservation",
                note="Supprimer, anonymiser ou remettre",
                resolved=True,
                clause_id="C7",
                quote="Le Client transmet son choix au plus tard trente jours calendaires avant l’expiration de la période de conservation.",
            ),
            TimeTerm(
                label="Revue des journaux d'accès",
                value_display="Tous les trimestres",
                kind="milestone",
                trigger_event="Suivi périodique de sécurité",
                note="Consignation écrite des anomalies",
                resolved=True,
                clause_id="C3",
                quote="examiner les journaux d’accès tous les trimestres et consigner les anomalies et leurs suites.",
            ),
        ],
        decision_gates=[
            DecisionGate(
                title="Sort final des données à l'expiration (art. 7)",
                question="Le Client notifie-t-il son choix 30 jours calendaires avant l'expiration ?",
                if_true="Le Sous-traitant exécute l'option choisie : suppression, anonymisation ou remise au destinataire désigné.",
                if_false="Signalement immédiat au Client et escalade auprès des deux référents contractuels.",
                silence_rule="Le contrat ne prévoit aucune opération par défaut.",
                exception="Toute modification des catégories ou durées exige un avenant écrit (art. 8).",
                clause_id="C7",
                quote="Le Client transmet son choix au plus tard trente jours calendaires avant l’expiration de la période de conservation. En l’absence de choix écrit, le Sous-traitant signale la situation au Client et escalade le dossier auprès des deux référents contractuels. Le contrat ne prévoit aucune opération par défaut.",
            )
        ],
        obligations=[
            Obligation(
                actor="Sous-traitant",
                topic="Hébergement et restauration sur instruction",
                action="Héberger l'historique d'assistance et restaurer les copies uniquement pour fournir le service.",
                deadline="Pendant toute la durée du contrat",
                clause_id="C1",
                quote="Le Sous-traitant héberge l’historique des demandes d’assistance des utilisateurs du Client et assure la restauration des copies de sauvegarde sur instruction du Client.",
            ),
            Obligation(
                actor="Sous-traitant",
                topic="Quatre garanties de sécurité cumulatives",
                action="Liste nominative à jour, chiffrement avec séparation des clés, armoire fermée et revue trimestrielle des journaux.",
                deadline="En continu et durant 3 ans post-fin",
                clause_id="C3",
                quote="Le Sous-traitant applique les quatre garanties cumulatives suivantes pendant toute la période où il conserve des données, y compris après la fin du contrat",
            ),
            Obligation(
                actor="Sous-traitant",
                topic="Alerte d'incident et conservation des preuves",
                action="Informer le Client avec les faits connus et conserver les éléments d'analyse nécessaires.",
                deadline="Dans les vingt-quatre heures",
                clause_id="C4",
                quote="Le Sous-traitant informe le Client dans les vingt-quatre heures suivant la constatation d’un incident qui affecte les données.",
            ),
            Obligation(
                actor="Client",
                topic="Désignation des interlocuteurs et sort final",
                action="Désigner les personnes habilitées et choisir suppression, anonymisation ou remise en fin de conservation.",
                deadline="Au plus tard 30 jours calendaires avant expiration",
                clause_id="C7",
                quote="À l’expiration de la période de conservation, le Sous-traitant exécute l’une des trois instructions écrites suivantes du Client : supprimer les données, les anonymiser, ou les remettre au destinataire désigné par le Client.",
            ),
        ],
        risks=[
            RiskItem(
                label="Absence d'instruction finale → blocage",
                severity="high",
                detail="Aucune suppression automatique : l'absence de choix écrit sous 30 jours calendaires impose une escalade contractuelle.",
                deadline="30 jours calendaires avant expiration",
                clause_id="C7",
            ),
            RiskItem(
                label="Incident de données : préavis 24 heures",
                severity="medium",
                detail="Alerte obligatoire sous 24 heures même si l'enquête technique demeure en cours.",
                deadline="24 heures",
                clause_id="C4",
            ),
        ],
        sections=[
            SectionBrief(
                id="S1",
                number=1,
                chapter="01 · Périmètre & instructions",
                title="Objet et finalité exclusive",
                summary="Hébergement et restauration sur instruction des demandes d'assistance (identifiants, coordonnées pro, contenu) sans réutilisation tierce.",
                key_points=["Usage strictement limité au service convenu", "Restauration sur instruction du Client"],
                clause_ids=["C1"],
            ),
            SectionBrief(
                id="S2",
                number=2,
                chapter="01 · Périmètre & instructions",
                title="Gouvernance des instructions écrites",
                summary="Interlocuteurs habilités désignés par le Client ; tenue d'un registre des instructions et signalement des demandes ambiguës.",
                key_points=["Registre d'instructions tenu par Orbite Archives", "Escalade des instructions ambiguës"],
                clause_ids=["C2"],
            ),
            SectionBrief(
                id="S3",
                number=3,
                chapter="02 · Sécurité & incidents",
                title="Quatre garanties cumulatives de sécurité",
                summary="Gestion nominative des accès, sauvegardes chiffrées à clés séparées, archivage papier sécurisé et revue trimestrielle des journaux d'accès.",
                key_points=["Garanties cumulatives sans ordre de priorité imposé", "Revue trimestrielle des anomalies"],
                clause_ids=["C3"],
            ),
            SectionBrief(
                id="S4",
                number=4,
                chapter="02 · Sécurité & incidents",
                title="Signalement d'incident sous 24 heures",
                summary="Notification sous vingt-quatre heures avec rapport progressif si l'investigation se poursuit et conservation des traces.",
                key_points=["Alerte initiale sous 24 h", "Conservation des preuves d'analyse"],
                clause_ids=["C4"],
            ),
            SectionBrief(
                id="S5",
                number=5,
                chapter="03 · Prix, durée & sortie",
                title="Redevance mensuelle (950 € HT) et durée",
                summary="Facturation de 950 € HT/mois entre le 1er février 2027 et le 31 janvier 2028, prorogeable par écrit avec report corrélatif de l'article 6.",
                key_points=["950 € HT / mois", "Prolongation écrite décale la fin effective"],
                clause_ids=["C5"],
            ),
            SectionBrief(
                id="S6",
                number=6,
                chapter="03 · Prix, durée & sortie",
                title="Conservation 3 ans, sort final et avenant",
                summary="Conservation 3 ans après la fin effective sous garanties de l'art. 3 ; choix écrit du Client 30 jours calendaires avant terme et contrôle annuel.",
                key_points=[
                    "3 ans post-contrat sous sécurité complète",
                    "Trois options exclusives sans opération par défaut",
                    "Compte rendu annuel et modifications par avenant signé",
                ],
                clause_ids=["C6", "C7", "C8"],
            ),
        ],
        statutes=[],
        unresolved_notes=[
            "Droit applicable et juridiction compétente non mentionnés dans ce contrat (analyse strictement contractuelle)."
        ],
        audit=AuditRecord(
            model="replay-verified",
            execution_mode="replay",
            jurisdiction="CONTRACT_ONLY",
            corpus_version="Analyse contractuelle sans corpus légal externe",
        ),
    )

    ir = verify_ir(ir, contract_text=text)
    DONNEES_OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    DONNEES_OUT_JSON.write_text(
        json.dumps(ir.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return ir


if __name__ == "__main__":
    for label, builder, path in (
        ("Mandat Suisse", build_sample_ir, OUT_JSON),
        ("Pacte Modèle", build_pacte_modele_ir, PACTE_OUT_JSON),
        ("Données EUR (Contrat seul)", build_donnees_contract_only_ir, DONNEES_OUT_JSON),
    ):
        built = builder()
        print(
            f"[{label}] -> {path.name}: {len(built.clauses)} clauses, "
            f"{built.audit.verified_contract_claims} verified, "
            f"{built.audit.unbound_claims} unbound, "
            f"{built.audit.verified_statutes} statutes, "
            f"placeholders={built.template_placeholders}"
        )
