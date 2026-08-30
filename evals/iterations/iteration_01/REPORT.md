# Évaluation — iteration_01

Corpus : `dataset_v2.jsonl` — 32 cas (0 en erreur) · durée moyenne 170.6s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 20 | 12 | fc_02, fc_en, bail_06, nda_02, nda_03, nda_04, saas_02, saas_04, dist_02, dist_03, trv_01, cns_01 |
| `gate_legal_rules_sourced` | 20 | 12 | fc_02, fc_en, bail_06, nda_02, nda_03, nda_04, saas_02, saas_04, dist_02, dist_03, trv_01, cns_01 |
| `gate_firewall` | 6 | 10 | fc_02, fc_07, tit_03, bail_02, nda_03, nda_05, saas_02, avt_04, ctn_02, cns_01 |
| `gate_page_cap` | 32 | 0 | — |
| `gate_template_flag` | 32 | 0 | — |
| `gate_number_consistency` | 8 | 10 | fc_02, fc_05, fc_06, bail_05, bail_06, saas_04, dist_02, avt_03, trv_01, cns_01 |
| `gate_forbidden_absent` | 32 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.018 | 28 |
| couverture des faits attendus | 0.937 | 28 |
| couverture des chips | 0.602 | 32 |
| score de grounding | 0.209 | 32 |
| taux de claims sourcés | 0.209 | 32 |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 7 | 0.0 | 0.734 | 0.499 | 0.251 | 1.0 | fc_02, fc_02, fc_02, fc_02, fc_05, fc_06, fc_07, fc_en, fc_en |
| cession_parts_sociales | 2 | 0.25 | 1.0 | 0.607 | 0.335 | 1.0 | tit_03 |
| bail_commercial | 5 | 0.0 | 0.955 | 0.718 | 0.506 | 1.0 | bail_02, bail_05, bail_06, bail_06, bail_06 |
| nda | 4 | 0.0 | 1.0 | 1.0 | 0.172 | 1.0 | nda_02, nda_02, nda_03, nda_03, nda_03, nda_04, nda_04, nda_05 |
| cgu_saas | 3 | 0.0 | 1.0 | 0.667 | 0.0 | 1.0 | saas_02, saas_02, saas_02, saas_04, saas_04, saas_04 |
| distribution | 3 | 0.0 | 1.0 | 0.595 | 0.107 | 1.0 | dist_02, dist_02, dist_02, dist_03, dist_03 |
| avenant_prestation | 3 | 0.0 | 1.0 | 0.222 | 0.0 | 1.0 | avt_03, avt_04 |
| pret_cautionnement | 2 | 0.0 | 1.0 | 0.333 | 0.355 | 1.0 | ctn_02 |
| contrat_travail | 1 | None | 1.0 | 0.75 | 0.0 | 1.0 | trv_01, trv_01, trv_01 |
| bail_habitation | 2 | None | 1.0 | 0.55 | 0.0 | 1.0 | cns_01, cns_01, cns_01, cns_01 |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 23 | 0.026 | 0.95 | 0.585 | 0.22 |
| mojibake | 3 | 0.0 | 0.879 | 0.69 | 0.107 |
| truncated | 3 | 0.0 | 0.875 | 0.819 | 0.103 |
| ocr | 3 | 0.0 | 0.97 | 0.43 | 0.333 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : trv_01, cns_01, lgf_cns_01
