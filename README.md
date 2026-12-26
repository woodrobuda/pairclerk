# pairclerk

**Copyright 2026 Roy Woods. Licensed under the Apache License, Version 2.0** (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES`, `PROVENANCE.md`).

> **Not MatchWare / Non-clinical / Synthetic-data-only:** Pairclerk is an independent Fellegi-Sunter-style record-linkage engine for research and educational use only. It is **not** MatchWare, is **not** a clinical MPI or medical device, and must **never** be used with real patient data (PHI). Automatic linking is **OFF** by default and the matcher never calls AI.

An independent Python/PostgreSQL and Rust record-linkage engine for synthetic evaluation. The implementation is an **independent Fellegi–Sunter-style design**. It does not reproduce, port, or claim equivalence to Matchware, and contains no legacy implementation code.

This is **research-only, synthetic-data-only**, and not a clinical system. The matcher has no hosted LLM, inference, patient-care, AI-summary, or identity payload transport. An optional, off-by-default, read-only AI access layer (`pairclerk.ai`: MCP server and web chat, **local models only**) can explain configuration, review workload and per-field evidence; it cannot review, merge or unmerge. See `docs/AI_ACCESS.md`. It has a hard kill switch: AI access is off unless `REPO_AI_ENABLED=1`, and `REPO_AI_DISABLED=1` always forces it off, even with a configured model; when off, `pairclerk-ai` exits with code 3 before touching the database or any model, and the matcher never needs the AI dependencies. Removal steps are in `docs/AI_ACCESS.md`. Execution is offline except for normal package downloads and authorized private-repository operations. There are no production connection defaults.

## Review posture


- **Off by default:** `MatchConfig.automatic_linking = False`. High raw score and eligibility together make only a `link_candidate` review; neither one executes a merge. Even an opt-in flag and a second synthetic-only environment acknowledgement cannot execute a link: there is no automatic execution adapter.
- **Five labeled multipass blockers:** tenant/type/value-qualified identifier, family-key/birth-month plus ambiguous day/month, house/street/postal, house/unit/street/city, and reversible name token hypotheses. Candidate pass labels merge across passes. An oversized block is partitioned by birth month and given name up to the pair cap. Any remainder is an explicit pending-review diagnostic, not a silent skip and not an unbounded pair list.
- **Interpretable comparisons:** scoped identifiers; house number, street, and unit kept distinct; edit distance for names, with minimum length; date distance and day/month transposition; city/postal/sex; an optional NYSIIS-inspired surname agreement requiring identical ASCII given/family context; and additional weak reversible name hypotheses. Positive name weights and positive address/city/postal weights use an experimental maximum-component bound so correlated fields are not added together. No uncredited nickname or transliteration table is bundled.
- **Name history:** observed FHIR HumanName(core/use)-shaped observations, version/provenance, period context, raw/normalized storage, and immutable name history. Unicode keys complement rather than replace observed text. See `docs/NAME_MATCHING.md`.
- **Weights:** fully labeled smoothed EM on generated train seed `71234`; missing values have no weight. Eight independent comparison fields produce raw `m`, `u` and log weight evidence plus a separately designated weak name hypothesis. A representative non-match u estimator is implemented but does not yet alter this baseline, which has redundant manufactured labels.
- **Degenerate safeguards:** common sex agreement and short qualified tokens have explicit provisional caps and cannot link alone. Malformed, placeholder, partial, and unscoped identifiers add no positive weight; raw values stay on the record. Empty/whitespace pairs are missing rather than agreement; CJK and non-Latin code points are preserved. Blank API keys, registry configuration, missing DB URL, uncalibrated parameters, and attempts to turn automatic linking or an advisory provider on are rejected. See `docs/SAFETY_REGRESSIONS.md` and `docs/IDENTIFIER_SAFEGUARDS.md`.
- **Difficult cases and offline advisory checks:** `docs/difficult_case_baseline.json` separates candidate retrieval, all-pair scoring, review labels, and executed links (zero). A separate adversarial fixture covers twins, households, multilingual names, weak identifiers, and blocking-cap misses. The advisory contract validates simulated responses only and does not call a model. See `docs/ADVISORY_OFFLINE.md`.
- **Human, non-transitive review:** the tenant-scoped expiring work queue contains source-qualified candidate evidence. A named reviewer can merge only an evidence-backed current singleton pair. Any pre-existing cluster edge or either non-singleton requires a new fresh whole-cluster re-review/rescore design; it does not chain implicitly. Rejected transaction/savepoint operations leave the task open and evidence intact.
- **Compensation:** merges and unmerges are append-only edges. Unmerge requires explicit per-record destination assignments restricted to the original edge's current destination and original source. Raw history is retained. No downstream care relationship propagation is attempted.
- **Migrations:** forward-only packaged SQL files with advisory locking, transactional application and SHA-256 drift rejection. TCP migration refuses to start unless the URL requires TLS 1.3 and `sslmode=verify-full`.
- **Database transport:** TCP, including loopback, requires TLS 1.3, a trusted CA file, and hostname verification. `sslmode=disable` is rejected. A Unix socket is only the explicit `pairclerk_transport=unix-socket-dev` development exception. See `docs/TRANSPORT_SECURITY.md`. No GUI is implemented; `pairclerk transport-check` prints the status envelope a future UI would render.
- **Security:** the official CI pipeline runs tests, reproducibility, Ruff, Semgrep, OSV-Scanner and gitleaks. No network identity-data adapter, remote LLM call, or accepted blank credential mechanism exists. Identifier encryption keys are environment-supplied.

## Reproduce locally

Python (verified 3.13.5 on Linux; project policy 3.12+) and PostgreSQL 15+ (verified 17.11 locally; CI service 17.x):

```bash
uv venv --python 3.13
uv pip install --python .venv/bin/python -r requirements.lock . pytest==9.2.0 ruff==0.17.4
.venv/bin/ruff check src tests --ignore E501
# Pure tests run without PostgreSQL. Database tests skip until a TLS URL is supplied.
.venv/bin/pytest
# TCP, including loopback, needs sslmode=verify-full, ssl_min_protocol_version=TLSv1.3,
# and an absolute sslrootcert. Do not use sslmode=disable.
# A development Unix socket additionally needs pairclerk_transport=unix-socket-dev.
.venv/bin/python -m pairclerk.evaluate --output docs/evaluation.json
```

Use the `.venv` interpreter consistently for module commands and installed scripts. CI installs the package non-editably so packaged SQL files, source and tests are tested from the installed distribution. Local development may reinstall `-e .` after packaging tests.

## Reproducible held-out baseline

`docs/evaluation.json` and `docs/EVALUATION.md` are generated from fixed seeds with disjoint labeled synthetic train/evaluation data. The headline metrics are:

| Measure | Current result |
|---|---:|
| Gold pairs | 140 true, 634 false |
| Blocking recall on labeled true pairs | 100% (140/140) |
| Link-or-review precision | 78.6517% (140/178) |
| Link-or-review recall | 100% (140/140) |
| False review candidates | 38/634 negative pairs |
| False splits | 0/140 |
| Hypothetical link candidates | 0 true/false at the raw threshold 9.0 |
| Actual merges executed in evaluation | 0 |

All 38 false review candidates are twin-like controls (38/144); other household controls are 0/490. Link or review candidates are **not merges**. Threshold/file provenance, per-pass recall, explicit large-block failures (including one 385-record address/city block, cap 25), name-shape strata and thresholds exploration are in the artifact. The operational candidate generator's skipped block means uncapped recall is not established through blocking alone; the recall above additionally scores all known labeled pairs to quantify matching without hiding false splits.

The report is synthetic regression evidence, not clinical, representative, fairness, security, or population evaluation. Do not select an operating threshold based solely on these manufactured labels. Scores are uncalibrated log-odds, not match probabilities; generated matching fractions are not calibrated outcome probabilities. Threshold/gate changes require subsequent gold-label evaluation on a different, independently reviewed corpus.

## Synthetic fixture boundary

All data and fixtures in this repository are **synthetically generated**. No legacy fixtures, real patient records, or third-party proprietary artifacts are included.

## Rust port

The `rust/` workspace is an independent port of the same Fellegi–Sunter experiment. Python remains the frozen reference. Automatic linking stays off. TCP connections require TLS 1.3 and certificate hostname verification. The matcher never calls an AI model. Optional advisory AI is behind `--features ai` and `REPO_AI_ENABLED=1`.

```bash
cd rust
cargo fmt --check
cargo clippy --all-targets --all-features -- -D warnings
cargo test --all-features
cargo run --bin pairclerk-parity -- --check
```

## Review web console

`pairclerk ui` serves a tenant-scoped review console with the same semantics as `pairclerk reviews`, `accept`
and `reject` (loopback by default; reviewers and tenants from `PAIRCLERK_UI_USERS`, created with
`pairclerk ui-user`). See the [user manual](docs/USER_MANUAL.md) ([DOCX](docs/USER_MANUAL.docx)) and the
[developer spec](docs/WEB_UI.md).

## Limitations and owner choices

- **Twins:** 38/144 distinct twin controls become reviews under this calibrated seed experiment, though 0 become hypothetical link candidates here. Choose hard additional identity disagreements/assisted-review cues versus burden-aware manual review. No clinical auto-link safety is shown.
- **Threshold/false-link budget:** the thresholds and weak caps are provisional. The owner must define an acceptable false-link budget and choose thresholds using representative labels instead of this small synthetic seed set.
- **Future full-cluster review:** safe and reproducible full-composition rescoring, evidence freshness and invariants are not implemented. Until they are, nontrivial merges remain disallowed, even if their current pair scores look strong. Define the required semantics before lifting this guard.
- **Blocking:** short-ID coverage, large-block handling and performance need explicit policies. Counts here are not evidence of no missed pairs in operational unlabeled populations.
- **Trust/context:** generated name collections do not demonstrate realistic alias coverage. Tables must declare version, exact source, acceptable license, coverage and false-link modes. Multicultural/coded name behavior is only limited hypothesis preservation.
- **Observations and unmerge:** provenance quality is submitter-dependent. Downstream membership reconciliation, concurrency, recovery and tenant isolation need deeper review before real application.
- **License:** Apache License, Version 2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES`, `PROVENANCE.md`). Copyright 2026 Roy Woods.

No automatic service, PR merge, package release, open-sourcing step or external data egress occurs in this branch's operation.
