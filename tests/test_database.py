from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError

from pairclerk.models import MatchResult, Person
from pairclerk.repository import (
    database,
    ingest_person,
    open_reviews,
    persist_match_run,
    resolve_distinct,
    review_merge,
    unmerge,
)


def person(record_id, first="Alan", last="Smith"):
    return Person(
        record_id=record_id, given_name=first, family_name=last, date_of_birth=date(1960, 1, 1)
    )


def result(left="a", right="b", decision="review"):
    from pairclerk.config import ALGORITHM_VERSION

    return MatchResult(
        left,
        right,
        ["pass2_family_key_birth", "pass3_address"],
        1.5,
        decision,
        [],
        ALGORITHM_VERSION,
        left_source="alpha",
        right_source="beta",
    )


def insert_pair(conn):
    a, b = (
        person("a").model_copy(update={"source": "alpha"}),
        person("b", last="Smyth").model_copy(update={"source": "beta"}),
    )
    a_id, b_id = ingest_person(conn, a), ingest_person(conn, b)
    persist_match_run(conn, "experiment", [result()], candidate_count=1)
    return conn, a_id, b_id



def test_fixture_url_rendering_preserves_synthetic_credentials():
    password = "synthetic-test-password"  # noqa: S105 - synthetic fixture, never real.
    endpoint = make_url("postgresql+psycopg://box:synthetic-test-password@localhost/db")
    rendered = endpoint.set(database="postgres").render_as_string(hide_password=False)
    assert make_url(rendered).password == password
    assert "***" not in rendered


def test_migrate_idempotent_reject_non_pg(fresh_db):
    from pairclerk.repository import migrate

    assert migrate(fresh_db.pairclerk_source_url) == []
    with pytest.raises(ValueError):
        database(":memory:")


def test_ingest_versioned_synthetic_record(fresh_db):
    with fresh_db.begin() as conn:
        cluster = ingest_person(conn, person("versioned"))
        rows = (
            conn.execute(
                sa.text("SELECT version,normalization_version,raw_payload FROM person_version")
            )
            .mappings()
            .all()
        )
        assert len(rows) == 1
        assert rows[0]["version"] == 1
        assert rows[0]["raw_payload"]["record_id"] == "versioned"
        assert (
            conn.execute(
                sa.text("SELECT COUNT(*) FROM identity_cluster WHERE id=:id"), {"id": cluster}
            ).scalar()
            == 1
        )


def test_review_queue_has_all_evidence_and_state_changes(fresh_db):
    with fresh_db.begin() as conn:
        insert_pair(conn)
        reviews = open_reviews(conn, "experiment")
        assert len(reviews) == 1
        assert reviews[0].blocking_passes == ["pass2_family_key_birth", "pass3_address"]
        assert reviews[0].algorithm_version == result().algorithm_version
        resolve_distinct(
            conn, "experiment", reviews[0].id, "reviewer", "different synthetic demographics"
        )
        assert not open_reviews(conn, "experiment")
        with pytest.raises(ValueError, match="resolved"):
            resolve_distinct(conn, "experiment", reviews[0].id, "reviewer", "again")
        assert conn.execute(sa.text("SELECT state FROM review_task")).scalar() == "distinct"


def test_scores_below_review_have_no_queue(fresh_db):
    with fresh_db.begin() as conn:
        persist_match_run(conn, "experiment", [result(decision="non_match")], candidate_count=1)
        assert open_reviews(conn, "experiment") == []


def test_review_merge_and_explicit_unmerge_preserve_all_history(fresh_db):
    with fresh_db.begin() as conn:
        _, source, destination = insert_pair(conn)
        review_id = open_reviews(conn, "experiment")[0].id
        edge = review_merge(
            conn, "experiment", review_id, "reviewer", "accepted on synthetic evidence"
        )
        current = conn.execute(
            sa.text("SELECT source,cluster_id FROM person_record ORDER BY external_id")
        ).all()
        assert {row.cluster_id for row in current} == {destination}
        assignments = [{"source": "alpha", "external_id": "a", "cluster_id": source}]
        reviewed_copy = [dict(item) for item in assignments]
        reverse = unmerge(conn, "experiment", edge, "reviewer", "compensating split", assignments)
        assert assignments == reviewed_copy, "Caller input must not be mutated"
        assert reverse != edge
        rows = (
            conn.execute(
                sa.text(
                    "SELECT source_cluster_id,destination_cluster_id,inverse_of,assignment FROM merge_edge ORDER BY id"
                )
            )
            .mappings()
            .all()
        )
        assert len(rows) == 2
        assert rows[1]["inverse_of"] == edge
        assert rows[1]["assignment"] == assignments
        assert conn.execute(
            sa.text("SELECT source,cluster_id FROM person_record WHERE external_id='a'")
        ).mappings().one() == {"source": "alpha", "cluster_id": source}
        assert (
            conn.execute(
                sa.text("SELECT state FROM identity_cluster WHERE id=:id"), {"id": source}
            ).scalar()
            == "active"
        )
        assert (
            conn.execute(sa.text("SELECT COUNT(*) FROM decision WHERE type='unlink'")).scalar() == 1
        )
        # Both current and historical membership assignments remain, without overwriting raw demographics.
        assert conn.execute(sa.text("SELECT COUNT(*) FROM cluster_membership")).scalar() == 5
        assert conn.execute(sa.text("SELECT COUNT(*) FROM person_version")).scalar() == 2


@pytest.mark.parametrize(
    "table,clause",
    [
        ("person_version", "raw_digest='x'"),
        ("candidate_pair", "raw_score=2"),
        ("merge_edge", "reason='rewritten'"),
        ("decision", "rationale='rewritten'"),
        ("match_run", "algorithm_version='rewritten'"),
    ],
)
def test_history_is_immutable(fresh_db, table, clause):
    with fresh_db.begin() as conn:
        insert_pair(conn)
        review_merge(
            conn, "experiment", open_reviews(conn, "experiment")[0].id, "reviewer", "merge"
        )
        with pytest.raises(ProgrammingError), conn.begin_nested():
            conn.exec_driver_sql(f"UPDATE {table} SET {clause}")  # noqa: S608 - constants determined by test matrix


def test_wrong_tenant_cannot_review(fresh_db):
    with fresh_db.begin() as conn:
        insert_pair(conn)
        with pytest.raises(ValueError, match="outside this tenant"), conn.begin_nested():
            resolve_distinct(conn, "other", 1, "other-reviewer", "different")
        assert len(open_reviews(conn, "experiment")) == 1


def test_no_executed_automatic_link_in_persist(fresh_db):
    with fresh_db.begin() as conn, pytest.raises(ValueError):
        persist_match_run(conn, "experiment", [result()], candidate_count=1, auto_linked_count=1)


def test_schema_tenant_scope_and_duplicate_inverse_constraints(fresh_db):
    with fresh_db.begin() as conn:
        insert_pair(conn)
        clauses = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_type='FOREIGN KEY'"
            )
        ).scalar()
        assert clauses >= 12
        assert (
            conn.execute(
                sa.text("SELECT COUNT(*) FROM pg_indexes WHERE indexname='merge_edge_one_inverse'")
            ).scalar()
            == 1
        )
