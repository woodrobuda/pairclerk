# Cross-language parity report

Copyright 2026 Roy Woods. Synthetic data only. Not a clinical MPI. Not MatchWare.

Frozen Python reference commit: `fa46083dd5e9b855866a6d7bcf502855a4d2a12d` (`main`).

Goldens and Rust test data are generated only from `src/pairclerk/synthetic.py`. No legacy fixtures are included.

## Held-out synthetic evaluation

Train seed `71234` (240 households); evaluation seed `842021` (120 households). Automatic linking off. Executed merges: 0.

| Measure | Python | Rust | Gap |
|---|---:|---:|---:|
| Gold true pairs | 140 | 140 | 0 |
| Gold false pairs | 634 | 634 | 0 |
| Blocking recall | 100% | 100% | 0 |
| Link-or-review precision | 78.6517% | 78.6517% | 0 |
| Link-or-review recall | 100% | 100% | 0 |
| False review candidates | 38 | 38 | 0 |
| False splits | 0 | 0 | 0 |
| Hypothetical link candidates | 0 | 0 | 0 |
| Candidate pairs | 1034 | 1034 | 0 |
| Labeled candidate pairs | 485 | 485 | 0 |
| Twin distinct false candidates | 38/144 | 38/144 | 0 |
| Household distinct false candidates | 0/490 | 0/490 | 0 |

`pairclerk-parity --check` reports `gap: 0` and `fail: 0`.

CI verifies the frozen Python matcher with `git diff --quiet <source_commit> HEAD -- <python_lib_and_test_paths>` and `fetch-depth: 0`. It does not require `HEAD == <sha>`.

## Mapped test coverage

| Python test area | Rust coverage |
|---|---|
| `tests/test_core.py` scoring, blocking, thresholds, evaluation counts | `rust/tests/core.rs` |
| Automatic linking off | `rust/tests/core.rs`, `rust/tests/review.rs` |
| `tests/test_transport_security.py` TLS fail-closed URL policy | `rust/tests/transport.rs` |
| `tests/test_web_ui.py` tenant scoping and roles | `rust/tests/review.rs` |
| `tests/test_safety_regressions.py` sex-only / weak identifier | `rust/tests/core.rs` |
| `tests/test_ai_kill_switch.py` AI off by default | `rust/tests/ai.rs` |
| Evaluation metrics | `rust/tests/core.rs`, `pairclerk-parity --check` |

## Deviations

- Python remains the reference implementation and is kept in the repository.
- SQLite in-memory is the Rust unit-test database path. Certificate-backed PostgreSQL remains required for the existing Python TLS integration tests.
- The Rust review console implements the same tenant, role, and decision semantics. It is a clean-room `axum` UI, not a byte-for-byte copy of the Python HTML templates.
