# Évaluation — iteration_04

Corpus : `dataset_v2.jsonl` — 32 cas (0 en erreur) · durée moyenne 118.7s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 32 | 0 | — |
| `gate_legal_rules_sourced` | 32 | 0 | — |
| `gate_firewall` | 13 | 0 | — |
| `gate_page_cap` | 32 | 0 | — |
| `gate_template_flag` | 32 | 0 | — |
| `gate_number_consistency` | 10 | 8 | fc_05, fc_en, tit_02, bail_05, bail_06, saas_02, saas_04, cns_01 |
| `gate_forbidden_absent` | 32 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.363 | 28 |
| couverture des faits attendus | 0.893 | 28 |
| couverture des chips | 0.605 | 32 |
| score de grounding | 0.762 | 32 |
| taux de claims sourcés | 0.762 | 32 |
| P3 — claims re-liés à une clause du contrat | 71 | — |
| P3 — claims re-liés à un autre article | 2 | — |
| P3 — claims déclassés (non vérifiés) | 21 | — |
| P3 — cas avec RÈGLES déclassées | 8 | — |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 7 | 0.5 | 0.658 | 0.605 | 0.689 | 1.0 | fc_05, fc_en |
| cession_parts_sociales | 2 | 0.25 | 1.0 | 0.607 | 0.91 | 1.0 | tit_02 |
| bail_commercial | 5 | 1.0 | 0.909 | 0.693 | 0.452 | 1.0 | bail_05, bail_06 |
| nda | 4 | 0.0 | 1.0 | 0.875 | 0.875 | 1.0 | — |
| cgu_saas | 3 | 0.0 | 1.0 | 0.667 | 0.98 | 1.0 | saas_02, saas_04 |
| distribution | 3 | 0.333 | 1.0 | 0.595 | 0.627 | 1.0 | — |
| avenant_prestation | 3 | 0.0 | 1.0 | 0.333 | 1.0 | 1.0 | — |
| pret_cautionnement | 2 | 0.333 | 1.0 | 0.333 | 0.715 | 1.0 | — |
| contrat_travail | 1 | None | 0.75 | 0.75 | 1.0 | 1.0 | — |
| bail_habitation | 2 | None | 0.834 | 0.375 | 0.865 | 1.0 | cns_01 |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 23 | 0.416 | 0.895 | 0.573 | 0.762 |
| mojibake | 3 | 0.311 | 0.879 | 0.774 | 0.673 |
| truncated | 3 | 0.0 | 0.875 | 0.861 | 0.977 |
| ocr | 3 | 0.444 | 0.909 | 0.43 | 0.633 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : —
