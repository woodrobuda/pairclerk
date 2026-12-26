# pairclerk developer specification

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only.

Pairclerk is an independent Fellegi–Sunter-style record-linkage engine (Apache-2.0, non-clinical, synthetic data only, not MatchWare). The Python implementation remains the reference specification for the Rust workspace in `rust/`.

## Invariants

- Automatic linking stays off. High scores create review candidates only.
- TCP database connections fail closed unless TLS 1.3 and certificate hostname verification succeed (`rustls` on the Rust path).
- The matcher never calls an AI model. AI, when enabled, only explains results already computed.
- Synthetic data only. No legacy fixtures are included; all tests and Rust goldens use synthetic data only.

## Layout

| Path | Role |
|---|---|
| `src/pairclerk/` | Frozen Python reference |
| `rust/` | Rust port: engine, CLI, TLS policy, review console, optional AI |
| `rust/goldens/` | Deterministic goldens generated from `src/pairclerk/synthetic.py` |
| `docs/` | User, developer, parity, and security records |

## Rust crate

`rust/` is a single crate `pairclerk` with library `pairclerk` and binaries `pairclerk`, `pairclerk-parity`, and optional `pairclerk-ai`.

Matching modules follow the Python names: normalize, identifier quality, blocking, compare, calibration, evidence policy, synthetic generator, evaluation.

Persistence uses `sqlx`. PostgreSQL is the production path. SQLite `:memory:` is the in-process test path for review and tenant-scope tests. Python database tests still use certificate-backed PostgreSQL.

The review console is `axum` + `tokio`, loopback by default, with the same viewer/reviewer roles and tenant 404 behaviour.

## AI

`--features ai` compiles the optional client. Runtime still requires `REPO_AI_ENABLED=1` and refuses to start when `REPO_AI_DISABLED=1`. The backend is OpenAI-compatible HTTP, including local models, and pairclerk accepts loopback endpoints only. Tools are tenant-scoped and read-only.

## Tests

```bash
cd rust
cargo test --all-features
cargo run --bin pairclerk-parity -- --check
```

Parity compares held-out synthetic evaluation counts and metrics against the frozen Python reference. Goldens are generated only from the seeded synthetic generator.
