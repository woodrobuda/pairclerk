"""Tenant-scoped PostgreSQL persistence and append-only identity history."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

from sqlalchemy import Connection, Engine, text

from .config import ALGORITHM_VERSION, NORMALIZATION_VERSION
from .evidence_policy import public_diagnostics
from .identifier_crypto import (
    associated_data,
    encrypt_identifier,
    equality_index,
    load_identifier_keys,
)
from .models import FieldContribution, MatchResult, NameObservation, NormalizedPerson, Person
from .normalize import normalize, observed_names


def database(url: str, *, isolation_level: str | None = None) -> Engine:
    """Open PostgreSQL only after the transport policy has negotiated."""
    from .transport_security import database as connect_database

    return connect_database(url, isolation_level=isolation_level)


def validate_runtime_configuration() -> dict[str, str]:
    """Blank or placeholder settings never authorize private services or crosswalk tables."""
    table_registry = os.getenv("PAIRCLERK_EVIDENCE_TABLE_REGISTRY", "")
    if "PAIRCLERK_EVIDENCE_TABLE_REGISTRY" in os.environ and not table_registry.strip():
        raise ValueError("Blank evidence table registry is not valid configuration")
    raw_key_names = ("PAIRCLERK_API_KEY", "PAIRCLERK_PROVIDER_API_KEY")
    for name in raw_key_names:
        if name in os.environ and not os.environ[name].strip():
            raise ValueError(f"{name} must not be blank or whitespace")
    automatic = os.getenv("PAIRCLERK_AUTOMATIC_LINKING")
    if automatic is not None and automatic.strip().lower() not in {"", "0", "false", "no", "off"}:
        raise ValueError("Automatic linking is disabled and cannot be enabled by configuration")
    provider = os.getenv("PAIRCLERK_ADVISORY_PROVIDER")
    if provider is not None and provider.strip():
        raise ValueError("AI advisory providers are disabled")
    advisory = os.getenv("PAIRCLERK_ADVISORY_ENABLED")
    if advisory is not None and advisory.strip().lower() not in {"", "0", "false", "no", "off"}:
        raise ValueError("AI advisory is disabled and cannot be enabled by configuration")
    # MIT/BSD/Apache licensed package names are recorded separately in DEPENDENCIES inventory.
    return {"mode": "offline-synthetic", "transport": "none"}


def migrations_path() -> Path:
    path = Path(__file__).with_name("migrations")
    if not path.is_dir():
        raise FileNotFoundError(
            "The installed package must include its pinned forward-only SQL migrations."
        )
    return path


def migrate(url: str) -> list[str]:
    engine = database(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(718395206)"))
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS schema_migration (name TEXT PRIMARY KEY, sha256 TEXT NOT NULL)"
                )
            )
            applied = []
            for path in sorted(migrations_path().glob("*.sql")):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                existing = conn.execute(
                    text("SELECT sha256 FROM schema_migration WHERE name=:name"),
                    {"name": path.name},
                ).scalar()
                if existing:
                    if existing != digest:
                        raise ValueError("Migration content changed; add a forward migration.")
                    continue
                conn.exec_driver_sql(path.read_text())
                conn.execute(
                    text("INSERT INTO schema_migration(name, sha256) VALUES (:name, :digest)"),
                    {"name": path.name, "digest": digest},
                )
                applied.append(path.name)
            return applied
    finally:
        engine.dispose()


def _store_protected_identifier(conn: Connection, person: Person, normalized: NormalizedPerson) -> str | None:
    """Encrypt raw and comparison values. Return a keyed equality index, never the value."""
    if not person.identifier or normalized.identifier_assessment is None:
        return None
    keys = load_identifier_keys()
    assessment = normalized.identifier_assessment
    index = None
    if assessment.block_exact and assessment.normalized_key and assessment.value_form == "full":
        index = equality_index(
            assessment.normalized_key,
            hmac_key=keys.hmac_key,
            scope=f"{person.tenant}|{assessment.scope_label}|{assessment.value_form}",
        )
    secrets = [("raw_identifier", person.identifier)]
    if assessment.normalized_key:
        secrets.append(("comparison_key", assessment.normalized_key))
    for purpose, plaintext in secrets:
        aad = associated_data(
            person.tenant,
            person.source,
            person.record_id,
            purpose,
            assessment.type_code,
            assessment.value_form,
        )
        nonce, ciphertext = encrypt_identifier(plaintext, key=keys.encryption_key, aad=aad)
        conn.execute(
            text(
                "INSERT INTO identifier_protection(tenant,source,external_id,version,purpose,alg,key_id,"
                "nonce,ciphertext,aad_scope,equality_index,type_code,value_form,quality_state) "
                "VALUES (:tenant,:source,:external,1,:purpose,'AES-256-GCM',:key_id,:nonce,:ciphertext,"
                ":aad,:equality,:type_code,:value_form,:quality)"
            ),
            {
                "tenant": person.tenant,
                "source": person.source,
                "external": person.record_id,
                "purpose": purpose,
                "key_id": keys.key_id,
                "nonce": nonce,
                "ciphertext": ciphertext,
                "aad": aad.decode("utf-8"),
                "equality": index if purpose == "comparison_key" else None,
                "type_code": assessment.type_code,
                "value_form": assessment.value_form,
                "quality": assessment.quality_state,
            },
        )
    return index


def ingest_person(conn: Connection, person: Person) -> int:
    load_identifier_keys()
    normalized = normalize(person)
    redacted = json.loads(person.model_dump_json())
    redacted["identifier"] = None
    redacted["identifier_protection"] = "aes-gcm" if person.identifier else "absent"
    cluster = conn.execute(
        text("INSERT INTO identity_cluster(tenant) VALUES (:tenant) RETURNING id"),
        {"tenant": person.tenant},
    ).scalar_one()
    params = {
        "tenant": person.tenant,
        "source": person.source,
        "external": person.record_id,
        "cluster": cluster,
        "version": NORMALIZATION_VERSION,
        "digest": hashlib.sha256(
            json.dumps(redacted, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "raw": json.dumps(redacted),
        "norm": json.dumps(normalized_payload(normalized)),
    }
    conn.execute(
        text(
            "INSERT INTO person_record(tenant,source,external_id,cluster_id) "
            "VALUES (:tenant,:source,:external,:cluster)"
        ),
        params,
    )
    equality = _store_protected_identifier(conn, person, normalized)
    params["norm"] = json.dumps(normalized_payload(normalized, equality_index=equality))
    conn.execute(
        text(
            "INSERT INTO person_version (tenant,source,external_id,version,raw_payload,normalized_payload,"
            "normalization_version,raw_digest) VALUES (:tenant,:source,:external,1,"
            "CAST(:raw AS jsonb),CAST(:norm AS jsonb),:version,:digest)"
        ),
        params,
    )
    conn.execute(
        text(
            "INSERT INTO cluster_membership(tenant,cluster_id,source,external_id) "
            "VALUES (:tenant,:cluster,:source,:external)"
        ),
        params,
    )
    ingest_name_observation(
        conn, person.tenant, person.source, person.record_id, observed_names(person)[0], 1
    )
    return cluster


def ingest_name_observation(
    conn: Connection,
    tenant: str,
    source: str,
    external: str,
    observation: NameObservation,
    sequence: int | None = None,
) -> int:
    payload = observation.model_dump_json()
    params = {
        "tenant": tenant,
        "source": source,
        "external": external,
        "given": json.dumps(observation.given),
        "family": observation.family,
        "use": observation.use,
        "text": observation.text,
        "provenance": observation.provenance,
        "digest": hashlib.sha256(payload.encode()).hexdigest(),
        "start": observation.period_start,
        "end": observation.period_end,
    }
    if sequence is None:
        sequence = conn.execute(
            text(
                "SELECT COUNT(*)+1 FROM person_name_observation WHERE tenant=:tenant AND source=:source AND external_id=:external"
            ),
            params,
        ).scalar_one()
    return conn.execute(
        text(
            "INSERT INTO person_name_observation(tenant,source,external_id,sequence,use,family,given,text,provenance,period_start,period_end,source_digest) "
            "VALUES (:tenant,:source,:external,:sequence,:use,:family,CAST(:given AS jsonb),:text,:provenance,:start,:end,:digest) RETURNING id"
        ),
        {**params, "sequence": sequence},
    ).scalar_one()


def normalized_payload(person: NormalizedPerson, *, equality_index: str | None = None) -> dict:
    """Persist comparison structure without raw or scorable identifier values."""
    return {
        "given_name": person.given_name,
        "family_name": person.family_name,
        "date_of_birth": str(person.date_of_birth or "") or None,
        "sex": person.sex,
        "house_number": person.house_number,
        "street_key": person.street_key,
        "unit": person.unit,
        "city": person.city,
        "postal_code": person.postal_code,
        "identifier": None,
        "identifier_equality_index": equality_index,
        "identifier_quality": (
            person.identifier_assessment.public_dict() if person.identifier_assessment else None
        ),
        "nysiis_name": person.nysiis_name,
        "name_observations": [
            observation.model_dump(mode="json") for observation in person.name_history
        ],
        "name_parse_keys": [asdict(parse) for parse in person.name_keys],
    }


def _public_contribution(item: FieldContribution) -> dict:
    data = vars(item).copy()
    data.pop("normalized_key", None)
    return data


def evidence(result: MatchResult) -> dict:
    """Explanation without identifier values. Raw synthetic rows stay on the person version."""
    return {
        "raw_score": result.raw_score,
        "decision": result.decision,
        "algorithm_version": result.algorithm_version,
        "blocking_passes": result.blocking_passes,
        "automatic_linking_enabled": False,
        "score_scale": "uncalibrated_log_odds",
        "calibrated_probability": None,
        "diagnostics": public_diagnostics(result.diagnostics),
        "per_field_contributions": [_public_contribution(item) for item in result.contributions],
    }


def persist_match_run(
    conn: Connection,
    tenant: str,
    results: list[MatchResult],
    *,
    candidate_count: int,
    auto_linked_count: int = 0,
) -> uuid.UUID:
    if candidate_count != len(results) or auto_linked_count:
        raise ValueError("Auto-linking is review-only in this baseline.")
    run_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO match_run(id,tenant,algorithm_version,normalization_version,configuration,"
            "candidate_count,auto_linked_count) VALUES (:id,:tenant,:algorithm,:normalization,"
            "CAST(:config AS jsonb),:count,:linked)"
        ),
        {
            "id": str(run_id),
            "tenant": tenant,
            "algorithm": ALGORITHM_VERSION,
            "normalization": NORMALIZATION_VERSION,
            "config": json.dumps(
                {
                    "automatic_linking": False,
                    "source": "independent-experiment",
                }
            ),
            "count": candidate_count,
            "linked": auto_linked_count,
        },
    )
    for result in results:
        left, right = result.left, result.right
        explanation = evidence(result)
        pair = conn.execute(
            text(
                "INSERT INTO candidate_pair(run_id,tenant,left_external_id,right_external_id,"
                "left_source,right_source,blocking_passes,raw_score,algorithm_version,"
                "per_field_contributions,proposed_decision,automatic_linking_enabled) "
                "VALUES (:run,:tenant,:left,:right,:left_source,:right_source,"
                "CAST(:passes AS jsonb),"
                ":score,:version,CAST(:fields AS jsonb),:decision,:automatic) RETURNING id"
            ),
            {
                "run": str(run_id),
                "tenant": tenant,
                "left": left,
                "right": right,
                "left_source": result.left_source,
                "right_source": result.right_source,
                "passes": json.dumps(result.blocking_passes),
                "score": result.raw_score,
                "version": result.algorithm_version,
                "fields": json.dumps(explanation["per_field_contributions"]),
                "decision": result.decision,
                "automatic": False,
            },
        ).scalar_one()
        if result.decision in {"review", "link_candidate"}:
            conn.execute(
                text(
                    "INSERT INTO review_task(tenant,candidate_id,expires_at) "
                    "VALUES (:tenant,:candidate,CURRENT_TIMESTAMP + INTERVAL '14 days')"
                ),
                {"tenant": tenant, "candidate": pair},
            )
    return run_id


def open_reviews(conn: Connection, tenant: str) -> list:
    return list(
        conn.execute(
            text(
                "SELECT c.left_external_id,c.right_external_id,c.raw_score,c.algorithm_version,"
                "c.blocking_passes,c.per_field_contributions,r.id,r.expires_at "
                "FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id "
                "WHERE r.tenant=:tenant AND r.state='open' AND r.expires_at > CURRENT_TIMESTAMP "
                "ORDER BY c.raw_score DESC"
            ),
            {"tenant": tenant},
        )
    )


def _resolve_review(
    conn: Connection, tenant: str, review_id: int, state: str, actor: str, why: str
) -> dict:
    row = conn.execute(
        text(
            "SELECT c.left_external_id,c.right_external_id,c.left_source,c.right_source,c.id "
            "FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id "
            "WHERE r.tenant=:tenant AND r.id=:id AND r.state='open' "
            "AND c.proposed_decision IN ('link_candidate','review') "
            "AND r.expires_at>CURRENT_TIMESTAMP FOR UPDATE"
        ),
        {"tenant": tenant, "id": review_id},
    ).one_or_none()
    if row is None:
        raise ValueError("Review is absent, expired, resolved, or outside this tenant.")
    updated = conn.execute(
        text(
            "UPDATE review_task SET state=:state,reviewer=:actor,rationale=:why,"
            "resolved_at=CURRENT_TIMESTAMP WHERE tenant=:tenant AND id=:id AND state='open'"
        ),
        {"tenant": tenant, "id": review_id, "state": state, "actor": actor, "why": why},
    ).rowcount
    if updated != 1:
        raise ValueError("Review changed concurrently; retry resolution.")
    return dict(
        zip(("left", "right", "left_source", "right_source", "candidate_id"), row, strict=True)
    )


def resolve_distinct(conn: Connection, tenant: str, review_id: int, actor: str, why: str) -> None:
    _resolve_review(conn, tenant, review_id, "distinct", actor, why)
    conn.execute(
        text(
            "INSERT INTO decision(tenant,review_id,type,actor,rationale) "
            "VALUES(:tenant,:id,'distinct',:actor,:why)"
        ),
        {"tenant": tenant, "id": review_id, "actor": actor, "why": why},
    )


def _locked_cluster(conn: Connection, tenant: str, source: str, external: str) -> dict:
    row = conn.execute(
        text(
            "SELECT pr.cluster_id,ic.version,ic.state FROM person_record pr "
            "JOIN identity_cluster ic ON ic.id=pr.cluster_id AND ic.tenant=pr.tenant "
            "WHERE pr.tenant=:tenant AND pr.source=:source AND pr.external_id=:external "
            "FOR UPDATE OF pr,ic"
        ),
        {"tenant": tenant, "source": source, "external": external},
    ).one_or_none()
    if row is None or row.state != "active":
        raise ValueError("An active current cluster is required.")
    return {
        "cluster_id": int(row.cluster_id),
        "version": int(row.version),
        "first_observed_version": int(row.version),
    }


def _lock_two(conn: Connection, tenant: str, ids: list[int]) -> dict[int, dict]:
    rows = (
        conn.execute(
            text(
                "SELECT id,state,version FROM identity_cluster "
                "WHERE tenant=:tenant AND id IN (:a,:b) ORDER BY id FOR UPDATE"
            ),
            {"tenant": tenant, "a": ids[0], "b": ids[1]},
        )
        .mappings()
        .all()
    )
    if len(rows) != 2 or any(row["state"] != "active" for row in rows):
        raise ValueError("Two active cluster identities are required.")
    return {int(row["id"]): dict(row) for row in rows}


def review_merge(conn: Connection, tenant: str, review_id: int, actor: str, why: str) -> int:
    """Allow two current singleton clusters; reject and roll back a rejected savepoint."""
    evidence = _resolve_review(conn, tenant, review_id, "merged", actor, why)
    left = _locked_cluster(conn, tenant, evidence["left_source"], evidence["left"])
    right = _locked_cluster(conn, tenant, evidence["right_source"], evidence["right"])
    if left["cluster_id"] == right["cluster_id"]:
        raise ValueError("The pair already shares a cluster.")
    history_count = conn.execute(
        text(
            "SELECT COUNT(*) FROM merge_edge WHERE tenant=:tenant AND ((source_cluster_id=:a OR destination_cluster_id=:a) OR (source_cluster_id=:b OR destination_cluster_id=:b))"
        ),
        {"tenant": tenant, "a": left["cluster_id"], "b": right["cluster_id"]},
    ).scalar_one()
    member_count = conn.execute(
        text(
            "SELECT COUNT(*) FROM cluster_membership WHERE tenant=:tenant AND (cluster_id=:a OR cluster_id=:b) AND effective"
        ),
        {"tenant": tenant, "a": left["cluster_id"], "b": right["cluster_id"]},
    ).scalar_one()
    if history_count or member_count != 2:
        raise ValueError(
            "Stale transitive evidence requires a fresh reviewed comparison of the current full cluster before merging"
        )
    rows = _lock_two(conn, tenant, [left["cluster_id"], right["cluster_id"]])
    edge = conn.execute(
        text(
            "INSERT INTO merge_edge(tenant,source_cluster_id,destination_cluster_id,evidence_id,actor,reason,"
            "prior_source_version,prior_destination_version) VALUES "
            "(:tenant,:source,:destination,:evidence,:actor,:why,:sv,:dv) RETURNING id"
        ),
        {
            "tenant": tenant,
            "source": left["cluster_id"],
            "destination": right["cluster_id"],
            "evidence": evidence["candidate_id"],
            "actor": actor,
            "why": why,
            "sv": rows[left["cluster_id"]]["version"],
            "dv": rows[right["cluster_id"]]["version"],
        },
    ).scalar_one()
    if (
        conn.execute(
            text(
                "UPDATE cluster_membership SET effective=FALSE,changed_at=CURRENT_TIMESTAMP "
                "WHERE tenant=:tenant AND cluster_id=:source AND effective"
            ),
            {"tenant": tenant, "source": left["cluster_id"]},
        ).rowcount
        == 0
    ):
        raise ValueError("Cannot merge an empty cluster.")
    conn.execute(
        text(
            "UPDATE person_record SET cluster_id=:destination,current_version=current_version+1 "
            "WHERE tenant=:tenant AND cluster_id=:source"
        ),
        {"tenant": tenant, "source": left["cluster_id"], "destination": right["cluster_id"]},
    )
    conn.execute(
        text(
            "INSERT INTO cluster_membership(tenant,cluster_id,source,external_id) "
            "SELECT :tenant,:destination,source,external_id FROM person_record "
            "WHERE tenant=:tenant AND cluster_id=:destination"
        ),
        {"tenant": tenant, "destination": right["cluster_id"]},
    )
    for cluster, state in ((right["cluster_id"], "active"), (left["cluster_id"], "merged")):
        conn.execute(
            text(
                "UPDATE identity_cluster SET state=:state,version=version+1 "
                "WHERE tenant=:tenant AND id=:id"
            ),
            {"tenant": tenant, "id": cluster, "state": state},
        )
    conn.execute(
        text(
            "INSERT INTO decision(tenant,review_id,merge_edge_id,type,actor,rationale) "
            "VALUES(:tenant,:review,:edge,'link',:actor,:why)"
        ),
        {"tenant": tenant, "review": review_id, "edge": edge, "actor": actor, "why": why},
    )
    return int(edge)


def unmerge(
    conn: Connection, tenant: str, merge_edge_id: int, actor: str, why: str, assignments: list[dict]
) -> int:
    """Append an inverse edge; move exactly the explicit member assignments."""
    edge = (
        conn.execute(
            text("SELECT * FROM merge_edge WHERE tenant=:tenant AND id=:id FOR UPDATE"),
            {"tenant": tenant, "id": merge_edge_id},
        )
        .mappings()
        .one_or_none()
    )
    if edge is None:
        raise ValueError("Merge edge not found.")
    if not assignments or not all(
        set(item) == {"source", "external_id", "cluster_id"} for item in assignments
    ):
        raise ValueError("Every assignment needs source, external_id, and cluster_id.")
    original_assignments = deepcopy(assignments)
    moves = []
    for item in deepcopy(assignments):
        to_cluster = int(item.pop("cluster_id"))
        if to_cluster not in {edge["source_cluster_id"], edge["destination_cluster_id"]}:
            raise ValueError("Unmerge destinations must belong to the original merge edge.")
        current = conn.execute(
            text(
                "SELECT cluster_id FROM person_record WHERE tenant=:tenant AND source=:source "
                "AND external_id=:external_id"
            ),
            {"tenant": tenant, **item},
        ).scalar_one_or_none()
        if current != edge["destination_cluster_id"] or current == to_cluster:
            raise ValueError("A destination cluster assignment is required.")
        moves.append((item, to_cluster))
    inverse = conn.execute(
        text(
            "INSERT INTO merge_edge(tenant,source_cluster_id,destination_cluster_id,inverse_of,evidence_id,"
            "actor,reason,assignment,prior_source_version,prior_destination_version) "
            "VALUES (:tenant,:dest,:source,:inverse,:evidence,:actor,:why,CAST(:assign AS jsonb),0,0) "
            "RETURNING id"
        ),
        {
            "tenant": tenant,
            "dest": edge["destination_cluster_id"],
            "source": edge["source_cluster_id"],
            "inverse": merge_edge_id,
            "evidence": edge["evidence_id"],
            "actor": actor,
            "why": why,
            "assign": json.dumps(original_assignments, separators=(",", ":")),
        },
    ).scalar_one()
    for item, cluster_id in moves:
        updated = conn.execute(
            text(
                "UPDATE cluster_membership SET effective=FALSE,changed_at=CURRENT_TIMESTAMP "
                "WHERE tenant=:tenant AND source=:source AND external_id=:external_id AND effective"
            ),
            {"tenant": tenant, **item},
        ).rowcount
        if updated != 1:
            raise ValueError("Expected effective assignment changed.")
        conn.execute(
            text(
                "UPDATE person_record SET cluster_id=:cluster,current_version=current_version+1 "
                "WHERE tenant=:tenant AND source=:source AND external_id=:external_id"
            ),
            {"tenant": tenant, "cluster": cluster_id, **item},
        )
        conn.execute(
            text(
                "INSERT INTO cluster_membership(tenant,cluster_id,source,external_id) "
                "VALUES (:tenant,:cluster,:source,:external_id)"
            ),
            {"tenant": tenant, "cluster": cluster_id, **item},
        )
    if any(cluster == edge["source_cluster_id"] for _, cluster in moves):
        conn.execute(
            text(
                "UPDATE identity_cluster SET state='active',version=version+1 "
                "WHERE tenant=:tenant AND id=:cluster"
            ),
            {"tenant": tenant, "cluster": edge["source_cluster_id"]},
        )
    conn.execute(
        text(
            "INSERT INTO decision(tenant,merge_edge_id,type,actor,rationale) "
            "VALUES(:tenant,:edge,'unlink',:actor,:why)"
        ),
        {"tenant": tenant, "edge": inverse, "actor": actor, "why": why},
    )
    return int(inverse)
