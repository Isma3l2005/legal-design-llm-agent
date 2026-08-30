# Évaluation — p3_smoke

Corpus : `dataset_v2.jsonl` — 3 cas (0 en erreur) · durée moyenne 170.3s

## Gates (invariants actuels)

| gate | pass | fail | failing cases |
|---|---|---|---|
| `gate_no_fabrication` | 3 | 0 | — |
| `gate_legal_rules_sourced` | 3 | 0 | — |
| `gate_firewall` | 1 | 0 | — |
| `gate_page_cap` | 3 | 0 | — |
| `gate_template_flag` | 3 | 0 | — |
| `gate_number_consistency` | 2 | 0 | — |
| `gate_forbidden_absent` | 3 | 0 | — |

## Mesures (les leviers P2/P3)

| métrique | moyenne | n |
|---|---|---|
| rappel des articles gouvernants (F2) | 0.8 | 2 |
| couverture des faits attendus | 0.811 | 3 |
| couverture des chips | 0.575 | 3 |
| score de grounding | 1.0 | 3 |
| taux de claims sourcés | 1.0 | 3 |
| P3 — claims re-liés à une clause du contrat | 1 | — |
| P3 — claims re-liés à un autre article | 0 | — |
| P3 — claims déclassés (non vérifiés) | 0 | — |
| P3 — cas avec RÈGLES déclassées | 0 | — |

## Par famille

| famille | n | rappel | faits | chips | grounding | title | gates KO |
|---|---|---|---|---|---|---|---|
| cession_fonds_commerce | 1 | 0.6 | 0.692 | 0.5 | 1.0 | 1.0 | — |
| bail_commercial | 1 | 1.0 | 0.909 | 0.625 | 1.0 | 1.0 | — |
| bail_habitation | 1 | None | 0.833 | 0.6 | 1.0 | 1.0 | — |

## Par pathologie

| pathologie | n | rappel | faits | chips | grounding |
|---|---|---|---|---|---|
| clean | 3 | 0.8 | 0.811 | 0.575 | 1.0 |

## Écart de régime (F3 — P2c attendu)

 cas hors corpus SANS avertissement de régime : —
