# Gap fixes

Author-written measurements on synthetic data. Not a release approval, not owner-approved policy, and not independent assurance. Automatic linking stays off. No live model is connected.

Commit series continues on draft PR https://github.com/woodrobuda/pairclerk/pull/2. The previous tip was `dd689f087bb8b9f48a198a860c3b5d8d1a3d3e74`.

## What changed

| Gap | Implementation | Residual |
|---|---|---|
| Oversized blocks dropped every pair | `blocking._consume_block` partitions by birth month and given name and emits pairs only inside groups of at most `2 * cap`. Larger subsets are `oversized_block_partitioned` with pending external ids. `unbounded_pairs_emitted` is false. | People who do not share the refinement key are not paired by that block. A block that stays over the cap is pending review, not retrieved. |
| House numbers were deleted from the street key | `parse_address` keeps house, street, and unit. Different house numbers are `house_number_conflict` with weight 0, not a veto. A missing house number is `street_only_not_proof` with weight 0. Raw address text stays on the person. | Street abbreviations are still a small ASCII list. This is not a postal parser. |
| Identifier values were stored in JSON | New ingests write AES-256-GCM ciphertext in `identifier_protection` and a separate HMAC equality index. Raw and normalized JSON set `identifier` to null. Keys are `PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY`, `PAIRCLERK_IDENTIFIER_HMAC_KEY`, and `PAIRCLERK_IDENTIFIER_KEY_ID`. Missing, short, or identical keys fail closed. Migration `0003` does not update or delete existing rows. | Python still holds plaintext on `NormalizedPerson` until it is discarded. Backups from before this migration can contain plaintext and were not rewritten. |
| Given and family weights were added | `score` keeps the strongest positive component in `{given_name, family_name}` and in `{address, city, postal_code}`, and does not stack the other positive or negative components. Parameter version `pairclerk-parameters-0.2-dependence-bound` is required. Older parameters fail closed. | The bound is experimental. It is not a fitted joint likelihood and not a clinical threshold. |

Missing identifiers still contribute nothing. There is no SSN-absence penalty. MRN differences are still not a blanket veto. Race and ethnicity are not features. Partial identifiers are encrypted when present and do not get an equality index.

## Held-out comparison, same seeds

Train `71234` (240 households), evaluation `842021` (120 households). Executed merges stay 0. All-pair scoring of 774 labeled pairs is still not operational candidate recall.

| Measure | Before `dd689f0` | After this change |
|---|---:|---:|
| Candidate-generator recall on 140 true pairs | 140/140 | 140/140 |
| `pass4` recall | 0.0, because a 385-record address block was skipped | 0.8928571428571429, same as `pass3` |
| Blocking-failure records | 1 skipped block, 385 records | 0 on this generator |
| Candidate pairs emitted | 1034 | 1034 |
| Link-or-review true pairs | 140 | 140 |
| False review candidates | 38 | 38 |
| Link labels | 0 | 0 |
| Executed links | 0 | 0 |

The decision counts did not move at the experimental thresholds 9.0 and 0.0. The retrieval change is the `pass4` recall and the disappearance of the skipped 385-record block. Those thresholds are not owner-approved.

## Adversarial fixture `adversarial-fixture-v1`

The original generator and legacy fixture bytes are unchanged. New rows use seed `20261107`.

- The shared-house true pair is now in the candidate generator with label `bounded_refinement`.
- A second cohort with identical birth month and given name stays pending review, with zero pairs emitted. That absence is explicit and is not called recall.
- Different house numbers do not get full address agreement.
- Simulated advisory statuses remain validator results, not model evidence.
