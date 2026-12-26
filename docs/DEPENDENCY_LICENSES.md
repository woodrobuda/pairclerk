# Local dependency license inventory

Generated on the isolated Python 3.13.5 local environment with `pip-licenses 5.5.5` and direct metadata/lockfile checks. **For inventory only; not legal clearance or a promise that all platforms/optional/native assets are covered.** Reported identifiers may differ from exact SPDX formatting.

| Package | Version | Reported license | Home/project page | Use |
|---|---|---|---|---|
| SQLAlchemy | 2.1.8 | MIT | https://www.sqlalchemy.org | Runtime PostgreSQL interface |
| psycopg | 3.3.8 | LGPL-3.0-only | https://psycopg.org | Runtime PostgreSQL driver |
| psycopg-binary | 3.3.8 | LGPL-3.0-only | https://psycopg.org | Runtime native binary distribution |
| pydantic | 2.14.3 | MIT | https://github.com/pydantic/pydantic | Runtime data models |
| pydantic-core | 2.50.4 | MIT | https://github.com/pydantic/pydantic | Runtime native validation |
| annotated-types | 0.8.0 | MIT | https://github.com/annotated-types/annotated-types | Runtime type annotations |
| typing-extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions | Transitive dependency on relevant versions/platforms |
| typing-inspection | 0.4.5 | MIT | https://github.com/pydantic/typing-inspection | Runtime/transitive type support |
| tzdata | 2025.3 | Apache-2.0 | https://github.com/python/tzdata | Platform-specific transitive dependency; required for Windows |
| pytest | 9.2.0 | MIT | https://docs.pytest.org/en/latest/ | Test tool |
| iniconfig | 2.3.1 | MIT | https://github.com/pytest-dev/iniconfig | pytest transitive dependency |
| pluggy | 1.7.0 | MIT | https://github.com/pytest-dev/pluggy | pytest transitive dependency |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging | pytest transitive dependency |
| Pygments | 2.21.0 | BSD-2-Clause | https://pygments.org | pytest transitive dependency |
| Ruff | 0.17.4 | MIT | https://docs.astral.sh/ruff | Lint tool |

`greenlet` is not installed or required by SQLAlchemy on this platform, so it is not silently asserted here. Hatchling is a build dependency; GitHub actions, uv, Semgrep, gitleaks, OSV-Scanner and their transitive dependencies are CI tooling. They are not included in this runtime table and must be separately inventoried/reviewed for public redistribution or bundled tooling.

Later observed metadata, still not a legal review, from the authoring environment after `cryptography` was added:

| Package | Version | Reported license | Scope |
|---|---|---|---|
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | Declared runtime; native code; not bundled in the candidate |
| cffi | 2.1.1 | MIT-0 | Transitive runtime; native; not bundled |
| pycparser | 3.12 | BSD-3-Clause | Transitive runtime; not bundled |
| hatchling | 1.33.0 | MIT | Build tool only; not bundled |
| build | 1.6.1 | MIT | Build frontend only; not bundled |

Optional `ai` extra (read-only AI access layer, `pairclerk.ai`), observed 2026-11-14 from installed package metadata on Python 3.12/3.13. Not bundled in the candidate; not a legal review:

| Package | Version | Reported license | Scope |
|---|---|---|---|
| mcp | 2.3.0 | MIT | Optional `ai` extra |
| mcp-types | 2.3.0 | MIT | Transitive (ai) |
| starlette | 1.10.0 | BSD-3-Clause | Transitive (ai) |
| uvicorn | 0.54.0 | BSD-3-Clause | Transitive (ai) |
| anyio | 4.16.0 | MIT | Transitive (ai) |
| httpx2 / httpcore2 | 2.16.0 | BSD-3-Clause | Transitive (ai) |
| sse-starlette | 3.6.0 | BSD-3-Clause | Transitive (ai) |
| jsonschema / jsonschema-specifications / referencing / rpds-py / attrs | 4.26.0 / 2025.9.1 / 0.37.0 / 2026.9.1 / 26.1.0 | MIT | Transitive (ai) |
| python-multipart | 0.0.33 | Apache-2.0 | Transitive (ai) |
| opentelemetry-api | 1.45.2 | Apache-2.0 | Transitive (ai) |
| pyjwt | 2.15.1 | MIT | Transitive (ai) |
| truststore | 0.10.5 | MIT | Transitive (ai) |
| click / idna | 8.5.1 / 3.20 | BSD-3-Clause | Transitive (ai) |
| h11 | 0.16.0 | MIT | Transitive (ai) |

`psycopg` and `psycopg-binary` stay LGPL-3.0-only. They are not copied into the candidate archive. Recording the expression is not permission to redistribute the wheels and not a compatibility determination. The machine-readable copy of this observation is `docs/SBOM.observed.json`.

`requirements.lock` and `uv.lock` carry concrete hashes. Review resolved artifacts on the actual target platform rather than treating this list as a redistribution notice. Runtime package code is not copied into this repository.
