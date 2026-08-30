# Évaluation — smoke2

Corpus : `dataset_v2.jsonl` — 3 cas (0 en erreur) · durée moyenne 334.8s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 2 | 1 | bail_02 |
| `gate_legal_rules_sourced` | 2 | 1 | bail_02 |
| `gate_firewall` | 1 | 0 | — |
| `gate_page_cap` | 3 | 0 | — |
| `gate_template_flag` | 3 | 0 | — |
| `gate_number_consistency` | 2 | 0 | — |
| `gate_forbidden_absent` | 3 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.0 | 2 |
| couverture des faits attendus | 0.863 | 3 |
| couverture des chips | 0.725 | 3 |
| score de grounding | 0.147 | 3 |
| taux de claims sourcés | 0.146 | 3 |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 1 | 0.0 | 0.923 | 0.75 | 0.0 | 1.0 | — |
| bail_commercial | 1 | 0.0 | 1.0 | 0.625 | 0.0 | 1.0 | bail_02, bail_02 |
| bail_habitation | 1 | None | 0.667 | 0.8 | 0.44 | 1.0 | — |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 3 | 0.0 | 0.863 | 0.725 | 0.147 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : lgf_cns_01
