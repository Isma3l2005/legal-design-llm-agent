# Matrice des Risques et Obligations Clés

**Document analysé :** Contrat de cession de titres (M&A)  
**Date d'analyse :** 9 août 2026  
**Source légale :** Code civil + Code de commerce (9 721 articles indexés)  
**Méthode :** RAG strict avec Firewall (existence + récupération + citation verbatim)

---

| Concept | Impact | Deadline |
|---------|--------|----------|
| **Earn-Out** | Complément de prix incertain, dépendant du chiffre d'affaires futur. Risque de litige sur le calcul et le paiement. | Payable après approbation des comptes des 3 exercices suivants |
| **Escrow** | Retenue de [MONTANT] euros sur le prix pour garantir les garanties. Libération progressive sur 24 mois, risque de perte si passif latent découvert. | Libération sur 24 mois après clôture |
| **Non-Compete** | Interdiction de concurrence pendant 3 ans, avec clause pénale forfaitaire. Risque de violation et de pénalités élevées. | 3 ans après la clôture |
| **Garanties** | Engagements étendus du cédant (propriété, comptes, passif). Recours limités au prix principal, mais période de garantie de 36 mois. | 36 mois après la clôture pour toute action en garantie |
| **Conditions Precedent** | Risque que la transaction ne se réalise pas si les autorisations (concurrence, réglementaires) ne sont pas obtenues ou si la due diligence n'est pas satisfaisante. | 180 jours pour réalisation, sinon caducité |

---

## Observations du Legal Design Agent

Cette matrice a été extraite automatiquement d'un contrat de cession de titres de 25 420 caractères.  
Le moteur a identifié 5 leviers économiques et juridiques critiques de l'opération, avec leur calendrier contractuel.

### Points de vigilance pour le conseil

1. **Earn-Out mal calibré** : le mécanisme est indexé sur le chiffre d'affaires consolidé post-clôture. Vérifier la définition comptable du chiffre d'affaires retenu et les règles d'ajustement.

2. **Escrow et Passif Latent** : la libération progressive (50 % / 30 % / 20 %) ne correspond pas à la période de garantie de 36 mois. Aligner les échéances de libération avec le risque de découverte de passif.

3. **Non-Concurrence** : clause de 3 ans avec clause pénale. Valider la proportionnalité au regard du secteur et de la jurisprudence en droit du travail.

4. **Plafond de responsabilité** : les recours au titre des garanties sont plafonnés au prix principal. Évaluer si ce plafond couvre les risques identifiés en due diligence.

5. **Conditions suspensives** : délai de 180 jours. Prévoir les conséquences juridiques et financières d'une caducité (coûts engagés, confidentialité).

---

> **Garantie méthodologique :** Chaque article cité par le moteur est vérifié par un Firewall à 3 niveaux : existence dans le corpus, récupération effective par RAG, correspondance mot-à-mot du texte. Le moteur ne valide qu'un article s'il peut en produire la preuve verbatim.
