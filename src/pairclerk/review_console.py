# Copyright 2026 Roy Woods
"""Tenant-scoped read models and reviewer identities for the HTTP review console.

Decisions are made only through the existing CLI semantics in :mod:`pairclerk.repository`
(``resolve_distinct`` = ``pairclerk reject``, ``review_merge`` = ``pairclerk accept``). This module adds read-only,
tenant-scoped queries for the side-by-side view and reviewer authentication for the console. Every query has
``tenant = :tenant`` in its WHERE clause so a review id from another tenant is indistinguishable from a
missing one. Identifier values are never selected: only whether an equality index is present or equal.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection

USERS_ENV = "PAIRCLERK_UI_USERS"
USERS_FILE_ENV = "PAIRCLERK_UI_USERS_FILE"
ROLES = ("viewer", "reviewer")
_ENTRY_RE = re.compile(
    r"^(?P<actor>[A-Za-z0-9._@-]{1,64}):(?P<role>viewer|reviewer):(?P<tenants>[A-Za-z0-9._-]{1,128}"
    r"(?:\|[A-Za-z0-9._-]{1,128})*):(?P<digest>[0-9a-f]{64})$"
)
COMPARED_FIELDS = (
    ("given_name", "Given name"),
    ("family_name", "Family name"),
    ("date_of_birth", "Date of birth"),
    ("sex", "Sex"),
    ("house_number", "House number"),
    ("street_key", "Street (normalized key)"),
    ("unit", "Unit"),
    ("city", "City"),
    ("postal_code", "Postal code"),
    ("nysiis_name", "NYSIIS name key"),
)


@dataclass(frozen=True)
class Reviewer:
    actor: str
    role: str
    tenants: frozenset[str]


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_user_entry(actor: str, role: str, tenants: list[str]) -> tuple[str, str]:
    """Return ``(token, entry)``; the token is shown once, only the digest goes into configuration."""
    token = secrets.token_urlsafe(32)
    entry = f"{actor}:{role}:{'|'.join(tenants)}:{hash_token(token)}"
    if not _ENTRY_RE.fullmatch(entry):
        raise ValueError("actor, role or tenant contains unsupported characters")
    return token, entry


def load_reviewers(spec: str | None = None) -> list[tuple[str, Reviewer]]:
    """Parse ``actor:role:tenant1|tenant2:sha256`` entries (comma or newline separated)."""
    if spec is None:
        path = os.getenv(USERS_FILE_ENV)
        if path:
            with open(path, encoding="utf-8") as handle:
                spec = handle.read()
        else:
            spec = os.getenv(USERS_ENV, "")
    out = []
    for raw in re.split(r"[,\n]", spec or ""):
        item = raw.strip()
        if not item or item.startswith("#"):
            continue
        match = _ENTRY_RE.fullmatch(item)
        if match is None:
            raise ValueError(f"{USERS_ENV} entries must look like actor:role:tenant[|tenant]:<sha256>")
        out.append((match["digest"], Reviewer(match["actor"], match["role"],
                                              frozenset(match["tenants"].split("|")))))
    return out


def authenticate(entries: list[tuple[str, Reviewer]], token: str) -> Reviewer | None:
    digest = hash_token(token)
    found = None
    for expected, reviewer in entries:  # constant-time compare against every entry
        if hmac.compare_digest(expected, digest):
            found = reviewer
    return found


def review_counts(conn: Connection, tenant: str) -> dict[str, int]:
    rows = conn.execute(
        text(
            "SELECT CASE WHEN state='open' AND expires_at<=CURRENT_TIMESTAMP THEN 'expired' ELSE state END "
            "AS s, COUNT(*) AS n FROM review_task WHERE tenant=:tenant GROUP BY 1"
        ),
        {"tenant": tenant},
    ).all()
    return {row.s: int(row.n) for row in rows}


def _latest_version(conn: Connection, tenant: str, source: str, external: str) -> dict | None:
    row = conn.execute(
        text(
            "SELECT version,normalized_payload,normalization_version FROM person_version "
            "WHERE tenant=:tenant AND source=:source AND external_id=:external "
            "ORDER BY version DESC LIMIT 1"
        ),
        {"tenant": tenant, "source": source, "external": external},
    ).mappings().one_or_none()
    return dict(row) if row else None


def _cluster(conn: Connection, tenant: str, source: str, external: str) -> dict | None:
    row = conn.execute(
        text(
            "SELECT pr.cluster_id,ic.state,ic.version FROM person_record pr JOIN identity_cluster ic "
            "ON ic.id=pr.cluster_id AND ic.tenant=pr.tenant "
            "WHERE pr.tenant=:tenant AND pr.source=:source AND pr.external_id=:external"
        ),
        {"tenant": tenant, "source": source, "external": external},
    ).mappings().one_or_none()
    return dict(row) if row else None


def review_detail(conn: Connection, tenant: str, review_id: int) -> dict | None:
    """Everything the side-by-side page needs, or ``None`` if absent or outside ``tenant``."""
    row = conn.execute(
        text(
            "SELECT r.id,r.state,r.reviewer,r.rationale,r.resolved_at,r.expires_at,"
            "(r.state='open' AND r.expires_at>CURRENT_TIMESTAMP) AS actionable,"
            "c.id AS candidate_id,c.run_id,c.left_source,c.left_external_id,c.right_source,c.right_external_id,"
            "c.raw_score,c.algorithm_version,c.blocking_passes,c.per_field_contributions,c.proposed_decision,"
            "c.created_at FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id AND c.tenant=r.tenant "
            "WHERE r.tenant=:tenant AND r.id=:id"
        ),
        {"tenant": tenant, "id": review_id},
    ).mappings().one_or_none()
    if row is None:
        return None
    detail = dict(row)
    sides = {}
    for side in ("left", "right"):
        source, external = detail[f"{side}_source"], detail[f"{side}_external_id"]
        version = _latest_version(conn, tenant, source, external)
        payload = (version or {}).get("normalized_payload") or {}
        sides[side] = {
            "source": source,
            "external_id": external,
            "version": (version or {}).get("version"),
            "fields": {key: payload.get(key) for key, _ in COMPARED_FIELDS},
            "identifier_index_present": bool(payload.get("identifier_equality_index")),
            "_index": payload.get("identifier_equality_index"),
            "cluster": _cluster(conn, tenant, source, external),
        }
    left_index, right_index = sides["left"].pop("_index"), sides["right"].pop("_index")
    detail["identifier_equality"] = (
        "absent" if not (left_index and right_index) else ("equal" if left_index == right_index else "different")
    )
    detail["sides"] = sides
    detail["decisions"] = [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT id,type,actor,rationale,merge_edge_id,created_at FROM decision "
                "WHERE tenant=:tenant AND review_id=:id ORDER BY id"
            ),
            {"tenant": tenant, "id": review_id},
        ).mappings()
    ]
    return detail


def recent_decisions(conn: Connection, tenant: str, limit: int = 200) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT d.id,d.type,d.actor,d.rationale,d.review_id,d.merge_edge_id,d.created_at "
                "FROM decision d WHERE d.tenant=:tenant ORDER BY d.id DESC LIMIT :limit"
            ),
            {"tenant": tenant, "limit": limit},
        ).mappings()
    ]
