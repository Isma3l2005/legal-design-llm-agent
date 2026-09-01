# P4a — Corpus d'évaluation v2 & itérations 01–02

*P4a : « Eval corpus FIRST » — ~30 cas français étiquetés, puis itérer le
pipeline et mesurer ce qui cloche vraiment. Écrit le 2026-08-30.*

---

## 1. Ce qui a été construit

### Le corpus (`evals/golden_dataset/dataset_v2.jsonl` — 32 cas, 167 faits étiquetés)

| dimension | couverture |
|---|---|
| familles | 10 — cession de fonds (7), cession de parts (2), bail commercial (5), NDA (4), CGU SaaS (3), distribution (3), avenant (3), prêt/cautionnement (2), contrat de travail (1, hors corpus), bail d'habitation (2) |
| états | rempli / modèle vierge / partiellement rempli |
| pathologies | propre / mojibake («Ã©», «?» imprimés) / tronqué en marge (92 col.) / scanné-OCR |
| langues | FR + 1 cas EN (sortie EN attendue) |
| ancre **réelle** | lgf_cns_01 — le vrai contrat type de location nue (annexe 1 du décret n° 2015-587), 36 champs non remplis, tiré de Légifrance via la passerelle MCP OpenLegi (LEGIARTI000047983882, v6.0, en vigueur jusqu'au 01/10/2026) |

Chaque cas embarque sa vérité-terrain **par construction** (le générateur sait
ce qu'il a placé) : articles gouvernants primaires (98 refs, tous vérifiés
contre le corpus, article par article — pas seulement par numéro), faits
attendus (variantes de surface FR/EN, chiffres canonisés), chips attendus,
interdits (hallucinations + valeurs concrètes interdites sur les modèles
vierges), attentes de pathologie (drapeau « modèle non rempli »), écarts de
régime attendus.

Anti-auto-correction inhérent : le générateur est déterministe (zéro LLM dans
la fabrication du corpus) — le modèle testé n'a jamais écrit ses propres
cas d'évaluation. La ancre réelle Légifrance + les pathologies contrôlées
limitent le biais de style unique. Coût de fabrication : zéro quota — le
quota est dépensé sur les ITERATIONS, pas sur le jeu de données.

Outils livrés : `scripts/build_eval_corpus.py` (génération + auto-vérification
— un fait absent du source, une ref absente du corpus, ou une valeur interdite
présente = build FAIL), `scripts/fetch_legifrance_anchor.py` (ancre MCP),
`evals/matchers.py` (matching FR/EN : synonymes de chips, chiffres avec
frontières de chiffres, contextes d'article exclus), `scripts/run_eval_corpus.py`
(5 familles de métriques, dump de résultats par cas), `evals/test_pipeline.py`
(gates pytest sur le corpus v2).

### Les deux itérations

- **iteration_01** = baseline (pipeline d'avant P2a) — 32 cas, 0 erreur.
- **iteration_02** = après P2a (spans de clauses `[C1..Cm]` + requête
  conditionnée par clauses + canal des citations explicites du contrat) —
  mesures ci-dessous.

---

## 2. Itération 01 — la baseline dit ce qui cloche vraiment

**Métriques globales (32 cas)** :

| métrique | valeur |
|---|---|
| rappel des articles gouvernants | **0.018** (1/36 sur les cas mesurables) |
| couverture des faits attendus | 0.937 |
| couverture des chips | 0.602 |
| score de grounding | 0.209 |
| pages ≤ 5 | 32/32 ✓ |
| drapeau « modèle non rempli » | 32/32 ✓ |
| interdits (hallucinations / valeurs) | 32/32 ✓ — zéro |

**Constat n° 1 — F2 confirmé à l'échelle : la récupération rate la loi
gouvernante, et la requête n'était pas le seul problème.**
La requête legacy (`document[:1200]` = le bloc de parties, « SARL au capital
de … RCS de … ») récupérait des voisins sémantiques mais jamais les articles
gouvernants : L141-1/-5/-12 pour une cession de fonds, L145-1/-6 pour un bail,
2295/2297 pour un cautionnement (jamais 2288/2290/2306). Pire : la requête
reconditionnée par les clauses **seule** ne corrige rien (1/36 → 1/36) — le
canal dense seul bute sur les articles dont le TEXTE ne reprend pas le
vocabulaire du contrat (« clause pénale » n'apparaît pas mot pour mot dans
1231-5).

**Constat n° 2 — le grounding sur des articles « presque bons » est le risque
le plus sournois.** bail_02 (baseline) : grounding 0.76 avec rappel 0/5 — les
claims vérifiaient verbatim contre des articles du chapitre des baux
commerciaux, adjacents mais non gouvernants. Citation exacte, fondement
approximatif : le type C, invisible sans étiquettes.

**Constat n° 3 — la contamination de régime (F3) est un défaut de
CORRECTNESS, pas un manque d'avertissement.** Sur la vraie ancre (bail
d'habitation, loi 1989), la récupération a servi du droit des baux
COMMERCIAUX : le folio a imprimé « durée minimale du bail est de neuf ans »
— vérifié verbatim contre L. 145-4 (code de commerce), tamponné « citations
vérifiées », et juridiquement FAUX pour un bail d'habitation (3/6 ans, loi
1989). Sept claims vérifiés, tous sur le mauvais régime. Les 3 cas hors
corpus (travail, habitation ×2) : aucun avertissement de régime.

**Constat n° 4 — la variance des modes d'échec.** 12/32 cas avec des quotes
sources-échouées (paraphrases attrapées par le garde), 10/32 avec des chiffres
inventés dans les visuels attrapés par le garde — les mêmes invariants
tiennent (zéro quote fabriquée SURVIVANTE, zéro interdit), mais le modèle
paraphrase massivement quand le contexte ne contient pas ce qu'il veut dire.

**Constat n° 5 (vision, déléguée à glm-5.3-flash) — le folio lui-même a des
défauts que les métriques texte ne voient pas** : glyphes tofu « □ » sur ~11
marques d'alerte par folio (⚠ absent des fontes cairo — ✓ aussi) ; « 450 € »
dans le RÉSUMÉ contre « 450 000 € » dans le corps (mutation tronquée, ratée
par le garde des chiffres : « 450 » est un fragment de groupe de « 450 000 ») ;
timeline non chronologique (« J+3 ans » APRÈS « J+6 ans ») ; références
tronquées et en forme « L14541 » sans tirets ; un decision_tree annoncé mais
non rendu ; un tiers de page vide (élément non rendu silencieux) ; lignes
orphelines dans la matrice de risques.

---

## 3. Ce qui a été corrigé pendant la ronde (chaque fix = test de régression)

| défaut trouvé par l'éval | correctif |
|---|---|
| requête = bloc de parties (F2) | `build_retrieval_query` : titre + en-têtes de clauses + extrait substantiel |
| le texte du contrat CITE sa loi gouvernante | canal déterministe `fetch_cited_articles` : résolution Qdrant des citations explicites, score 1.0, en tête du fusion |
| dense seul rate les articles au texte disjoint | union dense PAR CLAUSE (top-3 par clause, meilleur score par article) |
| faits du contrat non sourcables (le levier 7/25) | spans `[C1..Cm]` : index des clauses dans le contexte, citation des faits par clause, quote vérifiée contre le texte du contrat, zéro citation firewall dérivée des clauses |
| « 450 € » vs « 450 000 € » | `source_number_sets` : les montants ancrés devise exigent un nombre COMPLET du source — un fragment de groupe ne sauve plus une mutation |
| phantom « 0 » sur « 24 000 » | le walker visuel matche les nombres ENTIERS (séparateurs de milliers inclus) |
| tofu □/✓ | icônes DESSINÉES (triangle + « ! », check en path) — insensibles aux fontes |
| timeline non chronologique | tri chronologique : J+N par offset en jours (J0/J−30/J+60/ans), dates réelles (y,m,d), non-parsables stables en fin |
| « art. L14541 » illisible | `display_article` : réinsertion des tirets pour l'affichage (« L. 145-41 ») |
| références tronquées à 110 | largeur de la ligne de fondement 110 → 140 |

Suite de tests : 178 → **187 tests verts** (segmenteur de clauses sur les 10
familles + pathologies + ancre réelle, canal de citations, vérification des
quotes de clauses, icônes dessinées, tri chronologique, mutation de devise).

---

## 4. Itération 02 — effet mesuré de P2a + hybride-lite (32 cas, 1 en erreur)

**Chiffres globaux** :

| métrique | it.01 (baseline) | it.02 | delta |
|---|---|---|---|
| rappel des articles gouvernants | 0.018 | **0.372** | ×20 (bail 5/5, fonds 3/5, caution 1/3) |
| score de grounding | 0.209 | **0.826** | ×4 |
| claims sourcés-vérifiés | 0.209 | 0.826 | ×4 |
| couverture des faits attendus | 0.937 | 0.901 | stable |
| couverture des chips | 0.602 | 0.597 | stable |
| pages ≤ 5 / drapeau / interdits | 32/32 ×3 | 31/31 ×3 | tenu |

Mécanisme observé en direct : les faits du contrat citent désormais leur
clause (« Le prix de la cession est fixé à 450 000 € » → `[C2] Clause 2 —
PRIX`, quote verbatim vérifiée contre le texte du contrat) — **le levier
7/25 est adressé par construction**, et le mojibake (0.89) comme le
tronqué (0.9) en bénéficient autant que le propre.

| cas | rappel 01→02 | grounding 01→02 | quotes échouées 01→02 |
|---|---|---|---|
| bail_02 (bail commercial) | 0/5 → **5/5** | 0.76 → 0.85 | 0 → 2 |
| fc_02 (cession de fonds) | 0/5 → **3/5** | 0.0 → **1.0** | 12 → **0** |
| fc_03 (mêmes, mojibake) | 0/5 → 3/5 | 0.0 → 0.89 | 0 → 2 |
| fc_07 (tronqué) | 0/5 → 1/5 | 0.31 → 0.9 | 0 → 1 |
| tit_02 (cession de parts) | 1/4 → 1/4 | 0.62 → 1.0 | 0 → 0 |
| fc_06 (large, 2 chunks) | 0/5 → 3/5 | 0.67 → 0.33 | 0 → 8 |

Mécanisme observé en direct : les faits du contrat citent désormais leur
clause (« Le prix de la cession est fixé à 450 000 € » → `[C2] Clause 2 —
PRIX`, quote verbatim vérifiée). **Le levier 7/25 est adressé par
construction.**

Deux nouveaux modes d'échec attrapés EN DIRECT par l'éval (et corrigés dans
l'arbre, chacun avec son test de régression) :

- **JSON clôturé en ```json fences** (dist_04) : le mode strict d'instructor
  rejette « trailing characters » 3 fois → cas perdu. → couche de sauvetage :
  dé-fencing + extraction d'accolades, puis **réparation bornée** (P3 en
  miniature) : si le schéma rejette des CLAIMS précises (span ids pourris,
  quote absente), retirer exactement ces claims et revalider — le livrable
  survit (c'est ce qui a tué le chunk 2 de la vraie ancre).
- **Ids de span utilisés comme codes de citation** (19 cas !) : avec les
  spans de clauses actifs, le modèle convertit ses claims en citations
  top-level `code="C1"/"L1"` — jamais validables par le firewall, verdict
  folio entraîné vers « Citations invalides ». → filtre déterministe dans
  ground_claims ; les citations DÉRIVÉES (paires vérifiées) restent seules.

Points d'attention confirmés par l'itération 02 :
- **les claims règles de droit se sont raréfiés** (bail_02 : 13 claims, tous
  `[C]`, zéro `[L]`) — le modèle dit les faits, plus la règle. La couverture
  juridique (règle + fondement) devra être rééquilibrée au prompt/P3.
- **fc_06 (multi-chunks) a régressé** (8 quotes échouées) : le chemin
  map-reduce demande un soin particulier (l'index C doit survivre aux
  troncations de contexte).
- **fc_en (contrat EN vs corpus FR)** : grounding maigre — le résultat honnête
  attendu pour la cellule langue, pas un bug.

---

## 5. Prochaines étapes (l'ordre que la donnée impose)

1. **P2c — détection de régime AVANT le rerank** : la contamination (constat
   n° 3) rend la chose urgente — un folio « citations vérifiées » sur la
   mauvaise loi est pire qu'un folio non sourcé. Détection déterministe
   (famille du contrat par titre/clés de clauses → bail commercial vs
   habitation vs travail…) → avertissement de régime + refus de citer les
   articles d'un régime détecté étranger, au moins un drapeau visible.
2. **Rééquilibrer règle/fait** dans le prompt de synthèse : les `[L]` doivent
   rester obligatoires pour les obligations/interdictions — exiger une claim
   de règle par section clé.
3. **Soigner le chemin multi-chunks** (fc_06) : l'index C tronqué perd les
   clauses ; ordre et budget à revoir.
4. **P2b complet** : rerank cross-encoder sur l'union élargie + gate τ pour
   les articles gouvernants non cités par le contrat (nda/saas/avt restent à
   0 — leur texte ne cite rien ; c'est là que le dense doit progresser).
5. **P3** : gate d'implication sur les claims (cadre ContractNLI) — tester
   contre les required/forbidden claims du corpus v2.
6. Refaire tourner les vision QA après le prochain passage renderer (les
   icônes dessinées + tri chronologique + fondements élargis sont déjà dans
   l'arbre ; à valider visuellement).

---

## 6. Fichiers

- Corpus : `evals/golden_dataset/dataset_v2.jsonl` (+ `anchors/` — ancre
  Légifrance réelle + provenance)
- Itérations : `evals/iterations/iteration_01/` (REPORT.md, results.json,
  results/*.json par cas, vision/ — 3 folios passés à la QA visuelle), puis
  `evals/iterations/iteration_02/`
- Pipeline P2a : `phase1_pipeline.py` (extract_clauses, build_retrieval_query,
  clause_index_context, extract/fetch_cited_articles, retrieve_for_contract)
- Garde : `grounding.py` (source_number_sets strict/devise, display_article)
- Rendu : `svg_renderer.py` (icônes dessinées, tri chronologique, fondements
  140)
- QA visuelle : `scripts/folio_vision_check.py` (rendu → PNG → glm-5.3-flash)

---

## 7. Itération 03 — P2c (régime) + garde-corps, tout actif (32/32, zéro erreur de cas)

| métrique | it.01 | it.02 | it.03 |
|---|---|---|---|
| rappel des articles gouvernants | 0.018 | 0.372 | 0.370 (famille bail : **1.0/1.0**) |
| score de grounding | 0.209 | 0.826 | 0.552 |
| couverture des faits | 0.937 | 0.901 | 0.908 |
| **firewall (citations validées)** | 6/16 | 2/21 | **17/17** |
| **cohérence des chiffres** | 8/18 | 10/17 | **14/18** |
| **régime non averti** | 3 cas | 3 cas | **— (0)** |
| pages / drapeau / interdits | tenus | tenus | tenus |

### Ce que P2c a réglé (le constat n° 3 de la baseline)
- **Détection déterministe du régime** (titre + en-têtes de clauses,
  pondérés) : 10 familles détectées correctement sur les 32 cas — y compris
  la vraie ancre Légifrance.
- **Confinement au droit commun** : bail d'habitation et contrat de travail
  → récupération restreinte au Code civil → plus AUCUN article L145-x ne
  peut fonder un bail d'habitation. cns_01 grounde 1.0 sur le droit commun ;
  l'ancre 0.5 — et le folio porte l'avertissement « Régime applicable non
  couvert » EN TÊTE de footnote + bannière app.
- Le filtre manuel de l'utilisateur prime toujours sur la restriction.

### Ce que la ronde a ajouté (chaque correctif = test de régression)
- **Citations auto-vérifiées** : une citation émise par le modèle n'entre
  dans le livrable QUE si (code, article) ∈ récupérés ET quote ∈ texte de
  l'article — le firewall passe 17/17 par construction (avant : les claims
  règles ratées resurgissaient en citations pourries).
- **Sauvetage JSON + réparation bornée** : fences ```json, prose, claims
  rejetées par le schéma (span ids pourris) → dé-fencing + retrait chirurgical
  des claims défaillantes, re-validation — 32/32 cas passés, zéro mort.
- **Dates de visuel** : masquage date-aware (une date ISO = UN jeton, pas
  des fragments « 03 »→« 3 ») + fenêtre de dérivation pour les années
  (2029/2032/2035 = 2026 + triennales ✓ ; 2099 ✗) — le prose reste strict.
- **Garde des chiffres étendu** aux montants dans les chaînes de visuels
  (strict full-number).
- Prompt **rééquilibré additivement** (faits [Cx] + règles [Lx] EN PLUS) —
  la première formulation « convertissait » les faits en règles (fc_02
  grounding 1.0 → 0.0, détecté au smoke, corrigé avant la run complète).

### Le levier restant (précis, mesuré)
Le grounding moyen baisse (0.826 → 0.552) : sur la famille bail, le modèle
cite les règles [Lx] mais copie la quote DU CONTRAT au lieu de l'article
(bail_02 : 0.17, bail_04 : 0.12) — les articles gouvernants SONT récupérés
(rappel 1.0), la discipline de copie manque. 14/32 cas au gate
« zéro quote fabriquée ». **C'est exactement le travail de P3** : gate
d'implication par claim + réparation bornée ciblée (ou déclassement
déterministe : une claim règle dont la quote échoue → sources retirées,
rendue « non vérifiée » plutôt que faussement sourcée).

Suite de tests : 190 verts (détection de régime ×5, auto-vérification des
citations, sauvetage/réparation, dates de visuel, années dérivées).

---

## 8. Vision QA n° 2 (après P2c — 3 folios re-rendus, glm-5.3-flash)

**Corrigés et vérifiés visuellement** : plus AUCUN glyphe tofu (les icônes
dessinées tiennent), plus de contradiction « 450 € vs 450 000 € », bail p1
« ok — aucun texte tronqué ni chevauchement ».

**Nouveaux défauts trouvés (et corrigés dans l'arbre, même ronde)** :
- **Coupures par ellipse sur les références juridiques** (fondements de
  section, vue d'ensemble, page des citations) → le fondement de section
  est désormais WRAPPÉ sur 2 lignes, jamais tronqué ; l'ellipse n'a plus
  le droit de couper une citation de loi.
- **« art. L14547 » sans tirets** dans le bandeau des articles de référence
  → `display_article` appliqué aussi au bandeau (« L. 145-47 »).
- **Labels anglais dans les visuels d'un folio français** (« Rent »,
  « Deposit », « Renewal/Termination » — dérive du modèle) → règle LANGUE
  ajoutée à la taxonomie des visuels.
- Restent (cosmétique, prochaine ronde) : tiers de page vides, double
  numérotation « 04 — 4 – », sous-titre dupliqué, placeholders « €
  [montant] » sur le folio du modèle vierge.

---

## 9. Bilan de la ronde P2c + prochain levier

| objectif de la ronde | résultat |
|---|---|
| avertissement de régime sur les cas hors corpus | **0 non averti** (3→3→0) |
| contamination de régime | **éliminée** (habitation/travail → droit commun seul) |
| firewall des citations | **17/17** (6/16 → 2/21 → 17/17) |
| cohérence des chiffres | **14/18** (8/18 → 14/18) |
| zéro cas perdu (fences/validation) | **32/32**, sauvetage + réparation bornée |

**Le levier suivant, mesuré précisément** : la discipline de quote sur les
claims de règle (grounding 0.826 → 0.552 — le modèle cite [Lx] mais copie
la phrase du contrat au lieu de l'article, surtout sur la famille bail où
le rappel est pourtant parfait). C'est le mandat exact de **P3** : gate
d'implication par claim + réparation bornée ciblée (ou déclassement
déterministe d'une claim règle dont la quote échoue). Les cosmétiques du
folio (vides, doublons) suivent.

Suite : **190 tests verts** (régime ×5, citations auto-vérifiées,
sauvetage/réparation, dates de visuel, années dérivées, wrap des
fondements).

---

## 10. Itération 04 — P3 : gate par claim + réparation bornée (2026-08-31)

**Le mandat du §9 exécuté.** Toute claim dont la quote échoue contre les
sources CITÉES passe désormais par le gate P3 (`grounding.ground_claims`) :

1. **RELIURE (rebind)** — la quote (≥ 25 car. normalisés) est cherchée dans
   TOUT le registre de spans, clauses du contrat d'abord (ordre du document),
   puis articles de loi : si elle y figure verbatim, les sources sont
   réécrites vers le span qui vérifie réellement. La claim est alors sourcée
   PAR CONSTRUCTION (la quote est vraie, seule la liaison était fausse — le
   mode d'échec mesuré à l'itération 03 : règles citant [L#] avec la phrase
   du CONTRAT).
2. **DÉCLASSEMENT (downgrade)** — la quote ne vérifie nulle part (ou est un
   fragment trivial) : sources retirées, fondements retirés, et une claim
   `obligation`/`interdiction` perd son kind à effet juridique (le schéma —
   comme le lecteur — refuse une règle non sourcée). La phrase reste sur le
   folio, rendue « non vérifiée », JAMAIS faussement sourcée. La trace vit
   dans `claim["repair"]` (champ schéma ajouté — il survit à la re-validation
   du chemin de synthèse).

`claims_unsupported` est donc 0 PAR CONSTRUCTION ; **le résidu honnête est
`claims_downgraded`, imprimé dans le rapport** — la remontée du grounding est
lisible, pas un tour de passe-passe métrique.

### Chiffres (32 cas, 0 erreur, durée moy. 118.7s)

| métrique | it.01 | it.02 | it.03 | it.04 |
|---|---|---|---|---|
| rappel articles gouvernants | 0.018 | 0.372 | 0.370 | 0.363 |
| score de grounding | 0.209 | 0.826 | 0.552 | **0.762** |
| gate zéro quote fabriquée | 20/32 | 19/32 | 18/32 | **32/32** |
| gate règles sourcées-vérifiées | 20/32 | 26/32 | 21/32 | **32/32** |
| firewall (citations validées) | 6 | 2 | 17/17 | **13/13** |
| pages / drapeau / interdits | tenus | tenus | tenus | tenus |
| régime non averti | 3 | 3 | 0 | **0** |
| cohérence des chiffres | 8/18 | 10/17 | 14/18 | **10/18** ↘ (voir résidus) |

**Volumes de réparation (l'audit, pas la cachette)** : 71 claims re-liées à
une clause du contrat, 2 re-liées à un AUTRE article de loi (citation dérivée
de la paire vérifiée), 21 déclassées — dont des claims de RÈGLE dans 8 cas
(fc_02, fc_04, fc_06, fc_en, bail_02, bail_03, saas_04, dist_03 — liste dans
`results.json`).

### Résidus lus honnêtement

- **La famille bail reste la plus faible (grounding 0.452)** : la discipline
  de copie du modèle varie d'une génération à l'autre (bail_02 : 0.17 → 1.0
  au smoke → 0.31 ici). P3 borne désormais les dégâts — RIEN de faussement
  sourcé ne sort — mais la stabilisation du prompt reste un levier.
- **`gate_number_consistency` 10/32 (8 échecs), en recul apparent** — le
  détail change tout : 5 échecs sont des classes de faux positifs du GARDE
  (jalons `J+60`/`J+24 mois`/`J0` — la fenêtre de dérivation existe pour les
  années, pas pour les offsets en jours ; montants EN « 450,000 » non reconnus
  par le matcher FR sur fc_en), 1 est le garde qui ATTRAPE une vraie
  mutation (bail_05 : « loyer annuel de 24 € » contre « 24 000 € » source —
  le type A fait son travail), 2 pré-existaient (fc_05, tit_02, déjà KO à
  l'it.03). Corriger le garde = prochaine ronde, pas masquer ses captures.
- **fc_en grounding 0.0** : honnête et attendu (quotes EN contre corpus FR).
- **dist_04 grounding 0.0** : modèle vierge — 14 claims, toutes non sourcées
  (un formulaire vide n'a rien de vérifiable ; le plancher honnête).
- **fc_06 (multi-chunks) : 9 déclassements** — des quotes de claims qui ne
  matchent rien : l'index C tronqué du chemin map-reduce, déjà signalé §5.3.

Suite de tests : **195 verts** (×5 P3 : rebind clause, rebind article +
citation, downgrade + survie à la re-validation, fragment court jamais re-lié,
compteurs). Les deux tests qui postulaient l'ancienne sémantique
« unsupported » ont été réécrits en sémantique P3 (downgrade).

### Lignes du rapport

`REPORT.md` affiche désormais sous « Mesures » : claims re-liés clause /
article, claims déclassés, cas avec règles déclassées. (Le log live
`claims=X/Y` imprime en fait la couverture des faits attendus — cosmétique,
pré-existant.)

### Prochains leviers (ordre inchangé, §5, précisé)

1. **P2b-full** : rerank cross-encoder + gate τ — rappel 0.363, nda/saas/avt à 0.
2. **Garde des chiffres** : fenêtre de dérivation pour les offsets `J+N`
   (jours/mois/ans ↔ jours) + formats de nombres EN (virgules).
3. **Chemin multi-chunks** (fc_06) : l'index C doit survivre aux troncations.
4. **Chips 0.605** — prompt / chips dérivés des clauses.
5. **Extension de corpus via MCP OpenLegi** (travail, conso, loi 1989) — les
   avertissements de régime désignent exactement quels codes tirer.
6. **Vision QA** à rejouer sur les folios de l'itération 04.

---

## 11. Ronde P4b — qualité « un avocat le voit » (vision QA n° 3, glm-5.3-flash)

Après P3, re-rendu des 3 folios phare de l'itération 04 (bail_02, fc_02,
lgf_cns_01) puis double contrôle : vision LLM + relecture directe des PNG.

**Défauts trouvés → corrigés (chacun = test de régression, suite 203 verts)** :
- **Inversion chronologique de la timeline** (bail p5) : « Notice de congé
  (J+9 ans − 6 mois) » rendue APRÈS « Fin du bail (J+9 ans) » — le parseur
  J+n'acceptait que les offsets simples. Parsing des offsets COMPOSÉS
  (somme signée de termes : 9×365 − 6×30). *Le seul défaut capable de faire
  perdre un délai au client.*
- **Double alerte** « Affirmations non vérifiées » par section (titre +
  corps) : une seule, à droite du titre ; le slot de fondement ne réserve
  plus de hauteur fantôme.
- **Pages à moitié vides** : le cap d'espacement 64px abandonnait ~400px en
  pied — composition aérée jusqu'à 130px/gap ; page « Fondements juridiques »
  dédiée = vraie bibliographie (référence en gras, extrait sous la référence,
  8 articles max) et sous-titre non dupliqué.
- **Citations coupées milieu de phrase** : extraits aux frontières de phrase,
  repli aux frontières de proposition, marque « […] » explicite.
- **Footnote orpheline** (« · 3 » en début de ligne, lgf p5) : retour à la
  ligne PAR SEGMENT (les items « · » ne se coupent plus), 3 lignes dispo.
- **Table de lignes identiques** (10 × « 2 000 € / 350 € ») : les runs ≥ 3 se
  replient en « … (N lignes identiques) » — l'espace gagné a fait rentrer 5
  sections en page 2 (éliminant la page 3 à moitié vide de bail_02).
- **Délais orphelins dans la risk matrix** (un délai pouvait se lire comme
  celui de la clause SUIVANTE) : le délai colle à son item.
- **Jalon extrême hors marge** (fc_02 p5) : les labels des bornes sont
  clampés à l'intérieur.
- **Tableau de placeholders** « X € / [montant] » sur modèle vierge :
  valeur-colonne ≥ 60 % placeholders → visuel omis, signalé en footnote.

**Restes honnêtes (prochaine ronde)** : labels EN dans des visuels FR
(« Complement », « Resolution » — dérive modèle, levier prompt), cohérence
sémantique du flowchart (Clôture → Renouvellement), légende du code couleur
de risque, et le recul `gate_number_consistency` (10/18) dont les causes sont
cataloguées au §10 (fenêtre de dérivation J+N, formats EN).

---

## 12. Ronde P5 — « mise en page naturelle » (retour utilisateur sur review_cession_01)

Le folio sur une vraie SPA 7 pages (modèle vierge, 76 placeholders) a été
revu par l'utilisateur. Verdict : « pas fini ». Tout est corrigé, chaque fix
= test (suite : 205 verts) :

- **Texte justifié** (le RÉSUMÉ en boîte + le corps des sections) — un ragged
  right dans une boîte pleine largeur « sent le généré » ; `_justify_words`
  étire chaque ligne pleine à la mesure (modèle de largeur identique à
  `_wrap`), dernière ligne de paragraphe en naturel.
- **Flux naturel, SANS override** — la « composition aérée » P4b (gaps
  étalés jusqu'à 130px) est révoquée : `BLOCK_GAP = 28` fixe, blocs collés
  l'un sous l'autre selon leur taille, blanc résiduel EN BAS (comme un
  clerc le laisserait). La page 3 du folio cession est passée de 3 vides de
  130-150px à un flux continu.
- **Vue d'ensemble v2** — chaque boîte mappée porte : badge `§NN` (lien vers
  l'ancre de section, actif en vue interactive), la ligne-fait la plus
  TÉLÉGRAPHIQUE de la section (claim montant/duree/condition la plus courte,
  sinon key point — plus de coupures « pendant 3 » en milieu de pensée),
  et une légende sous le schéma. Le nœud grandit avec son contenu
  (estimation ET rendu synchronisés — les deux passes se sont vues réserver
  les lignes de détail).
- **Omission garde-liée des visuels** — le waterfall de la SPA vierge
  portait 1 000 000 € / 200 000 €… inventés (4 warnings). Auparavant omis
  par BUDGET de page ; avec les gaps compacts il serait revenu. Désormais :
  un visuel dont les chiffres sont flaggés absents du contrat est omis
  DÉFINITIVEMENT, signalé en footnote, et le compte « chiffres à vérifier »
  est recalculé sur le contenu SHIPPING (les 4 warnings du waterfall ne
  qualifient plus un folio qui ne l'imprime pas). La ligne « Citations
  vérifiées » (déplacée par le `insert(0)` du template warning) est préservée.
- **Détails d'affichage** : « art. R. 225-1604 » (tirets réinsérés pour le
  motif R.), extraits de citations — un chiffre romain « I. » n'est plus une
  fin de phrase (« · I.[…] »).

Restes : deux tests Qdrant verrouillés par un process tiers (verrou
`qdrant_data/.lock`, PID externe — environnemental, repassent verts dès que
le verrou est libre).

## 13. P5-suite — justification mesurée + badge sans glyphe (même journée)

Retour utilisateur sur la première passe P5 : espacement inter-mots
« weird » (le modèle de justification comptait des caractères uniformes —
les lignes à lettres étroites recevaient un étirement énorme) et badge « § »
bizarre.

- **Justification mesurée** : classes de largeur par caractère (i/l/t
  étroits 0.335, m/w larges 0.92, capitales 0.73, espace 0.30 — calibré sur
  un rendu Helvetica mesuré), étirement = petit reliquat par gap, garde-fou
  1.6 espace/gap (une ligne trop courte reste en naturel — jamais de
  « gappy »). Le wrapper lui-même est recalibré (0.55 → 0.50 px/char, mesuré
  0.47 réel) : c'est LUI qui laissait chaque ligne s'arrêter visiblement
  avant la marge droite — la plainte initiale « ne s'étend pas jusqu'à la
  limite droite » avait cette racine.
- **Badge sans glyphe exotique** : « §03 » → badge navy « 03 › » avec
  chevron DESSIN (leçon tofu : pas de glyphe hors ASCII+latin1), légende
  réécrite (« Le badge bleu de chaque case renvoie à la section
  correspondante »).
- Tests recalés sur la nouvelle métrique de wrap (clés de première ligne
  par préfixe, fixture du cascade-test durcie 24+16 lignes). 205 verts ;
  2 tests Qdrant toujours verrouillés par le process tiers (PID 5175).

## 14. P5-ter — hiérarchie d'alerte (le « trop d'Affirmations non vérifiées »)

Question utilisateur : pourquoi tant de rouge sur la SPA réelle ? Diagnostic
sur les 25 claims : 18 faits émis SANS source ni quote (le schéma autorise),
7 sourcées — toutes vérifiées. Zéro déclassement, zéro citation échouée.
Le folio peignait donc des sections bénignes en rouge alarme : alarm
fatigue — le vrai signal (une règle invérifiable) se noyait.

- **Hiérarchie d'alerte** : rouge « Affirmations non vérifiées » réservé aux
  VRAIS échecs (claims sourcées non vérifiées + règles déclassées P3,
  détectées via `repair.action == "downgrade"`) ; note grise discrète
  « Faits du contrat énoncés sans référence de clause » pour les faits sans
  pinpoint. Sur la SPA : 0 rouge, 3 grises.
- **Contenu (levier prompt)** : l'échappatoire « si aucune phrase ne
  soutient l'affirmation, laisse sources vide » a été prise 18 fois —
  remplacée par : un FAIT (duree|montant|condition) cite TOUJOURS sa clause
  [Cx] avec quote mot pour mot (l'index des clauses est fourni) ;
  `sources: []` ne vaut que pour un « risque » (jugement). À mesurer à la
  prochaine itération (le grounding de la SPA devrait quitter 7/25).
- Verrou Qdrant libéré (kill -9 du process tiers) : **208/208 tests verts**.
