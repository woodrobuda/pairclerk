# Identifier safeguards

This note maps the weak-identifier research goals onto this independent matcher. It is an implementation record, not a release approval, a calibration, or evidence of clinical accuracy. Author-written tests are regression checks only.

The matcher is not the legacy identity-broker scorer. No legacy scorer source was copied or imported. Fellegi–Sunter log weights already in this tree were kept for fields whose comparison level did not need to change.

Automatic linking stays off. Nothing here selects an operating threshold, qualifies the held-out labels, or chooses a license.

## Research goal to code

| Goal | Where it lives | Residual gap |
|---|---|---|
| Typed, issuer/system-scoped identifiers | `identifier_quality.assess_identifier`; `Person.identifier_system` / `identifier_assigner`; blocking tuple `(tenant, scope, key)` | Assigner is stored and is not a match feature. SSN aliases share one structural namespace. That namespace is not an SSA verification. |
| Malformed and placeholder values add no positive weight; raw text stays on the record | `assess_identifier` quality states; `non_scoring` skips `score`; `Person.identifier` is not rewritten | New rows store AES-GCM ciphertext and a separate HMAC equality index. Pre-migration JSON backups can still contain plaintext and are not rewritten. |
| Full versus partial | `value_form` `full`, `partial_last4`, `partial_other`. A 4-digit SSN claimed as full is coerced to `partial_last4`. Outcome `partial_overlap` is non-scoring | Partials are not a separate Fellegi–Sunter level. The three-level `m`/`u` tables are unchanged. The outcome code carries the distinction. |
| Format validity is not authenticity or ownership | `authenticity_claimed` is always false. `public_dict` says format is not authenticity and ownership is not claimed. `verified_external` is only a caller flag plus `verified_flag_not_ownership` | No issuer verification service is called. A caller-supplied verified flag is not proof the person owns the number. |
| Weak or partial identifier alone cannot qualify a link | `link_eligible` still ignores sex and identifier. `decide` also blocks `link_candidate` when independent support classes are under 2, support is not positive, or the identifier outcome is quarantined | `link_candidate` is still only a review label. The class minimum is an owner policy marked pending calibration, not an estimated likelihood threshold. |
| Length alone cannot establish strength | `MIN_PATTERN_LENGTH` is a floor. Placeholders, repeats, and sequential digits fail. A long alpha-only token is not strong without an explicit issuer system. Mixed tokens still need a declared type or system | “Strong” here means eligible for an exact scoped comparison. It does not mean globally unique. |
| Missing identifier is neutral | Outcome `missing_neutral`, `contribution is None`, same as other absent fields | A junk identifier is zero weight rather than missing, so a pair whose other fields are also empty follows the same prior/review rule as a fully missing pair. |
| Unicode source preservation and empty normalization | `Person.identifier` keeps the submitted text. Comparison keys are NFC plus casefold. Format, control, and whitespace-only strings become absent. Fullwidth characters are not compatibility-folded onto ASCII | Name keys elsewhere still use NFKD accent folding. That path was not redesigned. Identifier keys do not. |
| Pair support, contradiction, availability | `evidence_policy.pair_diagnostics` | Support excludes sex and counts only positive weight. It is not a calibrated match probability. |
| Correlation-aware classes | Given and family share `name_identity`. Address, city, and postal code share `geo`. Date of birth is already one field | The numeric Fellegi–Sunter weights for given and family are still added separately so the synthetic baseline weights stay in place. The link gate, not the weight table, applies the class cap. |
| No renormalized certainty | `score` adds `log(m/u)`. `score_scale` is `uncalibrated_log_odds`. `calibrated_probability` is always null | The supplied prior term is still added as given. This experiment’s prior helper is unchanged and is not a new probability model. |
| Do not count absolute conflicts as positive support | `support` sums contributions `> 0` excluding sex. `contradiction` keeps the signed negative sum | A same-system full government-identifier conflict still carries a negative Fellegi–Sunter weight. That weight is not added to support. It also blocks `link_candidate`. |
| Different MRNs are not a blanket veto | Outcome `mrn_difference_not_blanket_veto` forces contribution `0` when both MRNs are full and in the same system | An unscoped MRN is non-scoring. MRN strength requires `identifier_system`. Cross-system equality is `namespace_mismatch` with zero weight, not agreement. |
| No race or ethnicity matching | No such fields on `Person`. Comparison comments and name parsing do not infer them | A fairness audit by self-reported stratum is not implemented. |
| Automatic linking stays off, including config and CLI | `MatchConfig.automatic_linking` default false. `compare_pair` records false. `workflow._automatic` returns no merges. `PAIRCLERK_AUTOMATIC_LINKING` other than an explicit off value raises. The CLI has no enable switch | The existing opt-in flag still raises unless the synthetic acknowledgement is set, and still executes nothing after that acknowledgement. Persisted rows already reject a non-zero auto-link count. |
| Protect identifiers in new diagnostics; partial lookup needs a distinct keyed scope | `public_dict`, `public_diagnostics`, and `evidence` omit comparison keys. New ingests use AES-GCM plus a distinct HMAC equality key. Partial indexes are not created | In-memory assessments still hold `normalized_key` for scoring. Python cannot wipe that string. Keys are environment-supplied and fail closed. See `docs/GAP_FIXES.md`. |
| Patients without a usable identifier remain matchable | Missing and quarantined identifiers do not remove the person or zero the other fields | Held-out qualification of that behavior is still the existing synthetic baseline, not a new clinical claim. |
| Household and twin-like patterns do not auto-link | `twin_like` and `household_ambiguity` block `link_candidate` only. They do not create a merge and do not turn a non-match into a review | The flag is shared date of birth, family, and address with a different given name, or shared family and address without an exact date. It is triage, not a multiple-birth determination. Nickname variants in the synthetic generator can carry the same flag; at the current threshold they were already reviews, not links. |

## Decision labels

`link_candidate`, `review`, and `non_match` are unchanged as labels. A link label does not execute a merge. `route` remains `no_automatic_execution`.

Policy version: `pairclerk-identifier-policy-0.1-pending-calibration`. Normalization version for stored rows: `pairclerk-normalization-0.2`. The Fellegi–Sunter algorithm version string is unchanged.

## Verification recorded with this change

Local run on this branch, not a GitHub Actions run. The repository workflow triggers on pull requests to `main`; the repository workflow runs on pushes and pull requests to `main`.

- Ruff `check src tests --ignore E501`: passed.
- `pytest`: 113 passed, 0 skipped, against PostgreSQL 16 on localhost with a disposable `pairclerk_test` database and a password in the test URL. CI’s service is PostgreSQL 17. The SQL used here is the packaged forward migrations; this was not a PostgreSQL 17 rerun.
- Non-editable `pip install` of this tree succeeded before that pytest run.
- `python -m pairclerk.evaluate` reproduced `docs/evaluation.json` with no diff. Held-out counts are unchanged: 140/140 true pairs in link-or-review, 38 false review candidates, 0 link candidates, 0 executed merges. That is the existing synthetic baseline, not a new qualification.
- Semgrep, OSV-Scanner, and gitleaks were not executed in this environment.

These results do not close calibration, owner policy, licensing, or release gates.

## What this does not close

- Held-out threshold selection, false-link budget, and probability calibration.
- Owner sign-off, license choice, fixture redistribution rights, and public release.
- External identifier verification, fuzzy encrypted search, and a stored partial-identifier index.
- Whole-cluster re-review, concurrency, and cross-tenant production isolation.
- Independent test assurance. The new tests are part of the same change.
- The dependence bound is experimental and not owner-approved. In-memory identifier plaintext and pre-migration backups remain. See `docs/GAP_FIXES.md`.
