# Baseline synthetic evaluation

All metric records are manufactured and seeded. All evaluation inputs are synthetically generated; no legacy fixtures are included.

Train seed `71234` (240 households); held-out evaluation seed `842021` (120 households).
Link-candidate threshold: `9.0`; review threshold: `0.0`.
Automatic linking and executed automatic merges are **off / zero**.

| Metric | Result |
|---|---:|
| Blocking recall on 140 labeled true pairs | 100.0000% |
| Precision at link-or-review operating point | 78.6517% |
| Recall at link-or-review operating point | 100.0000% |
| False link-and-review candidates (negative gold pairs) | 38 / 634 |
| False splits (true pairs scored non-match) | 0 / 140 (0.0000%) |
| False merge operations | 0 |
| False hypothetical link candidates if future linking were enabled | 0 / 634 |
| Link candidates at current threshold, never executed | 0 |
| Blocking failures, uncapped coverage not claimed | 0 |

Subgroup details (negative control pairs): `{'twin_distinct': {'false_distinct_pairs': 144, 'false_link_review_candidates': 38}, 'other_household_distinct': {'false_distinct_pairs': 490, 'false_link_review_candidates': 0}}`. These false candidates are **not executed merges**.

The small labeled benchmark scores every labeled pair for metric coverage while counting blocking misses.
It is a separate scenario from cap-sensitive real-data candidate generation; large block failures are retained.
The observed large-block failures are `[]`. No candidate was silently truncated; uncapped recall was not proven for any skipped block.
Raw score is the prior term plus log(m/u) contributions after an experimental dependence bound: correlated name components do not all add, and correlated address components do not all add. It is not a calibrated probability.
The thresholds are a conservative starting experiment, not a validated probability or Matchware equivalence.

Household per-pass blocking recall is `{'pass1_protected_id': 0.0, 'pass2_family_key_birth': 0.4714285714285714, 'pass3_address': 0.8928571428571429, 'pass4_unit_address_city': 0.8928571428571429, 'pass5_name_token_hypothesis': 0.40714285714285714}`.
Name-shape micro-strata counts are `{'unicode_forms': {'truth': 12, 'candidate': 12, 'false_candidates': 0, 'missing': 0}, 'token_boundary_hypothesis': {'truth': 12, 'candidate': 12, 'false_candidates': 0, 'missing': 0}, 'order_hypothesis': {'truth': 12, 'candidate': 12, 'false_candidates': 0, 'missing': 0}, 'alias_history': {'truth': 12, 'candidate': 12, 'false_candidates': 0, 'missing': 0}, 'unrelated_name_control': {'truth': 0, 'candidate': 12, 'false_candidates': 12, 'missing': 0}, 'distinct_shared_token_control': {'truth': 0, 'candidate': 12, 'false_candidates': 12, 'missing': 0}}`; generated negative candidates are review/blocking candidates, not false links.
See `docs/evaluation.json` for pair counts, per-pass recall, explicit subgroup details, eligibility-aware threshold exploration, name strata, and the generator/calibration limitations.
