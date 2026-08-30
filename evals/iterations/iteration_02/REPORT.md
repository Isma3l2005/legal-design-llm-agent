# Évaluation — iteration_02

Corpus : `dataset_v2.jsonl` — 32 cas (1 en erreur) · durée moyenne 180.1s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 19 | 12 | fc_03, fc_04, fc_06, fc_07, fc_en, tit_03, bail_02, bail_05, nda_04, nda_05, dist_03, avt_04 |
| `gate_legal_rules_sourced` | 26 | 5 | fc_04, fc_en, bail_02, nda_04, dist_03 |
| `gate_firewall` | 2 | 19 | fc_03, fc_04, fc_06, fc_en, tit_02, tit_03, bail_02, bail_04, nda_02, nda_04, nda_05, saas_02, saas_03, dist_02, avt_02, avt_03, ctn_02, trv_01, cns_01 |
| `gate_page_cap` | 31 | 0 | — |
| `gate_template_flag` | 31 | 0 | — |
| `gate_number_consistency` | 10 | 7 | fc_05, bail_02, bail_05, bail_06, saas_04, avt_03, cns_01 |
| `gate_forbidden_absent` | 31 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.372 | 27 |
| couverture des faits attendus | 0.901 | 27 |
| couverture des chips | 0.597 | 31 |
| score de grounding | 0.826 | 31 |
| taux de claims sourcés | 0.826 | 31 |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 7 | 0.533 | 0.699 | 0.463 | 0.593 | 1.0 | fc_03, fc_03, fc_04, fc_04, fc_04, fc_05, fc_06, fc_06, fc_07, fc_en, fc_en, fc_en |
| cession_parts_sociales | 2 | 0.25 | 0.875 | 0.482 | 0.945 | 1.0 | tit_02, tit_03, tit_03 |
| bail_commercial | 5 | 1.0 | 0.886 | 0.668 | 0.62 | 1.0 | bail_02, bail_02, bail_02, bail_02, bail_04, bail_05, bail_05, bail_06 |
| nda | 4 | 0.0 | 1.0 | 0.875 | 0.948 | 1.0 | nda_02, nda_04, nda_04, nda_04, nda_05, nda_05 |
| cgu_saas | 3 | 0.0 | 1.0 | 0.667 | 1.0 | 1.0 | saas_02, saas_03, saas_04 |
| distribution | 2 | 0.333 | 1.0 | 0.714 | 0.94 | 1.0 | dist_02, dist_03, dist_03 |
| avenant_prestation | 3 | 0.0 | 1.0 | 0.333 | 0.933 | 1.0 | avt_02, avt_03, avt_03, avt_04 |
| pret_cautionnement | 2 | 0.333 | 1.0 | 0.333 | 1.0 | 1.0 | ctn_02 |
| contrat_travail | 1 | None | 1.0 | 1.0 | 1.0 | 1.0 | trv_01 |
| bail_habitation | 2 | None | 0.916 | 0.675 | 1.0 | 1.0 | cns_01, cns_01 |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 22 | 0.42 | 0.902 | 0.582 | 0.775 |
| mojibake | 3 | 0.311 | 0.909 | 0.702 | 0.883 |
| truncated | 3 | 0.067 | 0.875 | 0.764 | 0.967 |
| ocr | 3 | 0.444 | 0.909 | 0.43 | 1.0 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : trv_01, cns_01, lgf_cns_01
