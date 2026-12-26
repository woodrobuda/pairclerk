# PostgreSQL transport security

Automatic linking stays off. This document is the application-to-database transport contract. No graphical interface is implemented. A future UI can render the status envelope below; until that UI exists, the CLI is the only user-facing surface.

## TCP policy

Every TCP connection, including loopback, must include all of these:

- `sslmode=verify-full`
- `ssl_min_protocol_version=TLSv1.3`
- `sslrootcert` set to an absolute, readable CA file that is not world-writable

`sslmode=disable`, `allow`, `prefer`, `require`, and `verify-ca` are rejected before a socket is opened. TLS 1.2 is not an automatic exception. Missing parameters are a conflict, not a cue to lower security.

The client also rejects environment variables and URL forms that can bypass that policy: `PGSSLMODE`, `PGSSLROOTCERT`, other `PGSSL*` variables, `PGSERVICE`, `PGHOST`, `PGHOSTADDR`, multiple hosts, `hostaddr`, and unknown query parameters. Put the endpoint and TLS settings only in the URL.

A successful check reads `pg_stat_ssl` on the live connection. The reported protocol is that server value. Handshake failures do not invent a protocol version.

## Unix socket exception

A local development socket is not TLS. It is accepted only when the URL sets `pairclerk_transport=unix-socket-dev` and the socket directory is absolute and not world-writable. Loopback TCP cannot use this exception.

## Status envelope

`pairclerk transport-check` prints this JSON. Failures go to stderr and exit 2, before migration or other database work. Success exits 0. `ready: false` means the database is not ready; `severity` is `action_required`, not a security alarm screen. `gui_delivered` is always false.

| Field | Meaning |
|---|---|
| `code` | Stable machine code |
| `phase` | `configuration`, `negotiation`, or `verification` |
| `summary` | What happened, without secrets |
| `action` | What to change |
| `correlation_id` | Event id |
| `timestamp` | UTC timestamp |
| `transport` | `tcp`, `unix-socket`, or `unspecified` |
| `negotiated_protocol` | Server-reported protocol, or null when it was not read |
| `blocked` / `ready` | Whether use can proceed |
| `automatic_linking` | Always false |

Configuration failures are logged even though no socket was opened. The first log line for a code is kept; an identical code inside 60 seconds is not logged again. The CLI still returns the envelope for every invocation.

The envelope never includes passwords, keys, certificate contents, identifier values, raw DSNs, or filesystem paths.

## Server example

`deploy/postgres/postgresql-tls.conf.example` and `deploy/postgres/pg_hba.conf.example` are examples only. They do not change any running server. A real server must set `ssl=on`, `ssl_min_protocol_version=TLSv1.3`, certificate files readable only by the database user, and `hostnossl` reject rules. Those controls are outside this application and are not verified by reading the example files.

## Tests and CI

Author-written tests generate ephemeral certificates and clusters. Those files are not committed. The GitHub workflow on pull requests to `main` starts that kind of cluster and removes `sslmode=disable`. CI runs this harness on pushes and pull requests to `main`.
