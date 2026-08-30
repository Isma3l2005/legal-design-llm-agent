# Évaluation — iteration_03

Corpus : `dataset_v2.jsonl` — 32 cas (0 en erreur) · durée moyenne 131.4s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 18 | 14 | fc_03, fc_05, fc_06, tit_03, bail_02, bail_03, bail_04, bail_05, bail_06, saas_03, dist_03, dist_04, ctn_02, lgf_cns_01 |
| `gate_legal_rules_sourced` | 21 | 11 | fc_05, bail_02, bail_03, bail_04, bail_05, bail_06, saas_03, dist_03, dist_04, ctn_02, lgf_cns_01 |
| `gate_firewall` | 17 | 0 | — |
| `gate_page_cap` | 32 | 0 | — |
| `gate_template_flag` | 32 | 0 | — |
| `gate_number_consistency` | 14 | 4 | fc_02, fc_05, tit_02, trv_01 |
| `gate_forbidden_absent` | 32 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.37 | 28 |
| couverture des faits attendus | 0.908 | 28 |
| couverture des chips | 0.584 | 32 |
| score de grounding | 0.552 | 32 |
| taux de claims sourcés | 0.552 | 32 |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 7 | 0.533 | 0.744 | 0.505 | 0.753 | 1.0 | fc_02, fc_03, fc_05, fc_05, fc_05, fc_06 |
| cession_parts_sociales | 2 | 0.25 | 0.875 | 0.482 | 0.96 | 1.0 | tit_02, tit_03 |
| bail_commercial | 5 | 1.0 | 0.886 | 0.66 | 0.058 | 1.0 | bail_02, bail_02, bail_03, bail_03, bail_04, bail_04, bail_05, bail_05, bail_06, bail_06 |
| nda | 4 | 0.0 | 1.0 | 0.875 | 0.66 | 1.0 | — |
| cgu_saas | 3 | 0.0 | 1.0 | 0.667 | 0.373 | 1.0 | saas_03, saas_03 |
| distribution | 3 | 0.333 | 1.0 | 0.738 | 0.62 | 1.0 | dist_03, dist_03, dist_04, dist_04 |
| avenant_prestation | 3 | 0.0 | 1.0 | 0.333 | 0.347 | 1.0 | — |
| pret_cautionnement | 2 | 0.333 | 1.0 | 0.333 | 0.95 | 1.0 | ctn_02, ctn_02 |
| contrat_travail | 1 | None | 1.0 | 0.75 | 0.13 | 1.0 | trv_01 |
| bail_habitation | 2 | None | 0.834 | 0.375 | 0.75 | 1.0 | lgf_cns_01, lgf_cns_01 |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 23 | 0.416 | 0.893 | 0.57 | 0.544 |
| mojibake | 3 | 0.311 | 0.879 | 0.702 | 0.833 |
| truncated | 3 | 0.067 | 1.0 | 0.722 | 0.417 |
| ocr | 3 | 0.444 | 0.939 | 0.43 | 0.47 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : —
