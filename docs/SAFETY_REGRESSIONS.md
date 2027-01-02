# Safety regression requirements

These requirements came from lessons about another identity-matching scorer. No source code from that scorer was read, copied, or imported. All tests here are independently written against this experiment.

| Requirement | Independent handling and regression coverage |
|---|---|
| 1. Agreement on a weak field such as sex must never create a high/linkable score. | `test_sex_only_agreement_never_produces_high_or_linkable_result`: distinct names plus sex agreement stays below the link threshold. A deliberately overwrought sex-m/u assignment is capped to `log(0.65/0.45)`; eligibility requires actual positive evidence beyond sex/identifier. |
| 2. A short or one-digit identifier match carries little weight and never links alone. | Parametrized blank tokens are missing/neutral. One-character and three-character tokens are partial and `non_scoring`: they add no weight, even if a later calibration overweights the partial level. A scored short-qualified partial, if one is ever emitted, remains capped at `log(0.2/0.75)`. Length is not strength. See `docs/IDENTIFIER_SAFEGUARDS.md`. |
| 3. Empty/missing values on both sides are not agreement. | Whitespace IDs and name fields become missing. All eight absent comparison fields have `missing=True` and `contribution=None`, so they do not enter the score. |
| 4. CJK and other non-Latin normalization must preserve distinctions. | The test matrix checks distinct CJK/Korean, Han vs Hanzi and Cyrillic names retain different non-ASCII keys and have disagreement rather than exact equivalence. Preserve the original observation and alternative keys, never destructive transliteration. |
| 5. Cluster merges must be transitive-safe and require fresh review. | A direct A*B reviewed merge is followed by direct A*C review/merge and preflight attempts. Both are refused because the current cluster has history; a savepoint restores the A*C task to open, persists no new edge, and leaves the third record distinct. Current implementation permits reviewer-authorized singleton/singleton only. |
| 6. Blank API keys or blank configuration must never be treated as valid. | Empty, whitespace and mixed-whitespace API/registry environment values are rejected when present; missing DB URL, missing calibration inputs, and absent scoring weights are rejected. With no key variable present, this offline toy still reports offline-synthetic/no-transport: it never exchanges credentials. |

Other related coverage includes tenant-scoped review access, immutable history, undo only to original-edge destinations, source-qualified evidence ordering, explicit reviewer identity/reason strings, and no-execution routing. Automatic linking remains disabled by default, in persisted-state constraints, and on the CLI/config path (`PAIRCLERK_AUTOMATIC_LINKING` cannot enable it).

Identifier safeguards beyond the original six rows are specified in `docs/IDENTIFIER_SAFEGUARDS.md` and `tests/test_identifier_safeguards.py`. Those tests are author-written regression checks. They are not independent assurance, a calibration, or a clinical-accuracy claim.

A test is a regression specification, not evidence that real patient safety or matching fairness has been validated. Threshold policy, twins, permitted future whole-cluster review evidence, and deployment permissions remain owner decisions.
