# Provenance

Copyright 2026 Roy Woods

Pairclerk is an independent Fellegi-Sunter-style probabilistic record-linkage
engine written from scratch in Python (PostgreSQL/SQLAlchemy) and Rust
(Axum/SQLx).

## Disclaimers

- **Not MatchWare:** Pairclerk is an independent implementation. It is **not**
  MatchWare, does not reproduce, port, or claim equivalence to MatchWare, and
  contains no legacy third-party source code, binaries, schemas, or data.
- **Non-clinical / research only:** Pairclerk is not a clinical MPI or medical
  device and must not be used for clinical care or to store, process, or
  transmit real patient or protected health information (PHI).
- **Synthetic data only:** All datasets, evaluation benchmarks, and tests in
  this repository are generated synthetically. No legacy fixtures or real
  patient records are included.
- **Safety posture:** Automatic linking is **OFF** by default
  (`MatchConfig.automatic_linking = False`), and the core matcher never calls
  AI.

## Licensing

Pairclerk is released under the **Apache License, Version 2.0** (see `LICENSE`,
`NOTICE`, and `THIRD_PARTY_NOTICES`).
