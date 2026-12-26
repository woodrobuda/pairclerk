# Security scan record

Copyright 2026 Roy Woods. Private repository. Synthetic data only.

This record describes the scans run for the Rust port. It is not a certification.

## Required posture

- Repository stays private. No `LICENSE` file is added.
- Automatic linking stays off.
- TCP database connections require TLS 1.3 and hostname verification.
- The matcher never calls an AI model.
- Identifier values are not written into review or AI explanations.

## Scans

| Scan | Scope | Result |
|---|---|---|
| Ruff | Python `src` and `tests` | pass |
| Semgrep `p/python` | existing CI job | run in CI |
| OSV-Scanner | repository lockfiles | run in CI; `RUSTSEC-2026-0543` (`chrono` unmaintained, no fix) is ignored in `osv-scanner.toml` because `sqlx` still requires it |
| gitleaks | working tree | run in CI |
| pip-audit | Python environment | no known vulnerabilities found |
| `cargo audit` | `rust/Cargo.lock` | no vulnerabilities; one unmaintained warning for transitive `chrono` required by `sqlx` |
| `cargo deny check` | licenses and advisories | advisories ok, bans ok, licenses ok, sources ok |

Rust crates used by the port are required to carry OSI-approved licenses (MIT, Apache-2.0, BSD, ISC, and the other expressions allowed in `rust/deny.toml`).

Python `psycopg` remains LGPL-3.0-only in the observed metadata and is not bundled. That observation is unchanged.

## Notes

Local scan output is appended below after the commands complete. CI re-runs the same classes of scan on the pull request.
