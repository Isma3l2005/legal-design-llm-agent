# Évaluation — smoke

Corpus : `dataset_v2.jsonl` — 3 cas (0 en erreur) · durée moyenne 233.1s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 1 | 2 | fc_02, lgf_cns_01 |
| `gate_legal_rules_sourced` | 1 | 2 | fc_02, lgf_cns_01 |
| `gate_firewall` | 1 | 0 | — |
| `gate_page_cap` | 3 | 0 | — |
| `gate_template_flag` | 3 | 0 | — |
| `gate_number_consistency` | 1 | 1 | bail_02 |
| `gate_forbidden_absent` | 3 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.0 | 2 |
| couverture des faits attendus | 0.867 | 3 |
| couverture des chips | 0.658 | 3 |
| score de grounding | 0.043 | 3 |
| taux de claims sourcés | 0.044 | 3 |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 1 | 0.0 | 0.692 | 0.5 | 0.0 | 1.0 | fc_02, fc_02 |
| bail_commercial | 1 | 0.0 | 0.909 | 0.875 | 0.0 | 1.0 | bail_02 |
| bail_habitation | 1 | None | 1.0 | 0.6 | 0.13 | 1.0 | lgf_cns_01, lgf_cns_01 |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 3 | 0.0 | 0.867 | 0.658 | 0.043 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : lgf_cns_01
