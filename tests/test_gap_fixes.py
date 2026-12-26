"""Before/after checks for retrieval, address, identifier storage, and name dependence.

Author-written regression evidence, not independent assurance or a clinical calibration.
"""

import base64
import json
from dataclasses import replace
from datetime import date

import pytest

from pairclerk.blocking import generate_candidates
from pairclerk.compare import compare, initialize_parameters, prior, score
from pairclerk.config import DEFAULT_CONFIG, SCORING_PARAMETER_VERSION
from pairclerk.identifier_crypto import decrypt_identifier, encrypt_identifier, load_identifier_keys
from pairclerk.models import FieldContribution, Person
from pairclerk.normalize import legacy_numberless_street_key, normalize
from pairclerk.repository import normalized_payload

KEY_ENV = {
    "PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY": base64.b64encode(bytes(range(32))).decode("ascii"),
    "PAIRCLERK_IDENTIFIER_HMAC_KEY": base64.b64encode(bytes(range(32, 64))).decode("ascii"),
    "PAIRCLERK_IDENTIFIER_KEY_ID": "test-key",
}
SAMPLE_SSN = "412-33-4455"


def _keys(monkeypatch):
    for name, value in KEY_ENV.items():
        monkeypatch.setenv(name, value)
    return load_identifier_keys()


def _score(left, right):
    from pairclerk.compare import compare_pair
    from pairclerk.models import Candidate

    by_id = {left.record_id: normalize(left), right.record_id: normalize(right)}
    return compare_pair(
        Candidate(left.record_id, right.record_id, set()),
        by_id,
        initialize_parameters(DEFAULT_CONFIG),
        prior(1, 10_000),
    )


def test_oversized_block_is_partitioned_instead_of_skipped():
    people = [
        normalize(
            Person(
                record_id=f"p{index}",
                given_name="Alex" if index < 2 else f"Name{index}",
                date_of_birth=date(1970, 1, 15) if index < 2 else None,
                address="1 Shared Road",
                city="Capville",
            )
        )
        for index in range(60)
    ]
    candidates, failures = generate_candidates(people, cap=25)
    assert ("p0", "p1") in candidates
    assert "bounded_refinement" in candidates[("p0", "p1")].labels
    assert all(item["unbounded_pairs_emitted"] is False for item in failures)
    assert any(item["records_in_block"] == 60 and item["coverage"] == "partial" for item in failures)
    identical = [
        normalize(
            Person(
                record_id=f"q{index}",
                given_name="Same",
                date_of_birth=date(1971, 2, 2),
                address="9 Shared Road",
                city="Capville",
            )
        )
        for index in range(80)
    ]
    none, overflow = generate_candidates(identical, cap=25)
    assert none == {}
    assert overflow[0]["people_pending_review"] == 80
    assert overflow[0]["pairs_emitted_from_bounded_subsets"] == 0
    assert len(overflow[0]["pending_review_external_ids"]) == 80


def test_house_numbers_are_not_false_full_address_agreement():
    assert legacy_numberless_street_key("13 East Road") == legacy_numberless_street_key("14 East Road")
    left = normalize(Person(record_id="a", given_name="Ana", family_name="Seo", address="13 East Road"))
    right = normalize(Person(record_id="b", given_name="Ana", family_name="Seo", address="14 East Road"))
    assert left.record.address == "13 East Road"
    found = next(item for item in compare(left, right) if item.field == "address")
    assert found.outcome == "house_number_conflict"
    scored = _score(
        Person(
            record_id="a",
            given_name="Ana",
            family_name="Seo",
            date_of_birth=date(1981, 1, 1),
            address="13 East Road",
            city="Exampleton",
        ),
        Person(
            record_id="b",
            given_name="Ana",
            family_name="Seo",
            date_of_birth=date(1981, 1, 1),
            address="14 East Road",
            city="Exampleton",
        ),
    )
    address = next(item for item in scored.contributions if item.field == "address")
    assert address.contribution == 0
    assert scored.decision != "non_match"
    missing_house = _score(
        Person(record_id="a", address="East Road", city="Exampleton"),
        Person(record_id="b", address="East Road", city="Exampleton"),
    )
    street_only = next(item for item in missing_house.contributions if item.field == "address")
    assert street_only.outcome == "street_only_not_proof"
    assert street_only.contribution == 0
    raw_left = "12 서울 강남대로"
    raw_right = "13 서울 강남대로"
    multilingual = compare(
        normalize(Person(record_id="a", address=raw_left)),
        normalize(Person(record_id="b", address=raw_right)),
    )
    assert normalize(Person(record_id="a", address=raw_left)).record.address == raw_left
    assert next(item for item in multilingual if item.field == "address").outcome == "house_number_conflict"


def test_correlated_name_weights_do_not_add_under_adverse_calibration():
    config = initialize_parameters(DEFAULT_CONFIG)
    hostile = replace(
        config,
        m_probabilities={
            **config.m_probabilities,
            "given_name": {"agreement": 1 - 2e-12, "partial": 1e-12, "disagreement": 1e-12},
            "family_name": {"agreement": 1 - 2e-12, "partial": 1e-12, "disagreement": 1e-12},
        },
        u_probabilities={
            **config.u_probabilities,
            "given_name": {"agreement": 1e-12, "partial": 1.0, "disagreement": 1.0},
            "family_name": {"agreement": 1e-12, "partial": 1.0, "disagreement": 1.0},
        },
    )
    given = FieldContribution("given_name", "agreement")
    family = FieldContribution("family_name", "agreement")
    score([given, family], hostile, 0.0)
    assert given.marginal_contribution > 10
    assert family.marginal_contribution > 10
    assert given.contribution + family.contribution == pytest.approx(
        max(given.marginal_contribution, family.marginal_contribution)
    )
    stale = replace(config, parameter_version="pairclerk-parameters-0.1-independent")
    with pytest.raises(ValueError, match="invalidated calibration"):
        score([FieldContribution("sex", "missing", missing=True)], stale, 0.0)
    assert config.parameter_version == SCORING_PARAMETER_VERSION
    no_ssn = _score(
        Person(record_id="a", given_name="Ana", family_name="Seo", date_of_birth=date(1981, 1, 1)),
        Person(record_id="b", given_name="Ana", family_name="Seo", date_of_birth=date(1981, 1, 1)),
    )
    identifier = next(item for item in no_ssn.contributions if item.field == "identifier")
    assert identifier.contribution is None
    assert identifier.missing is True


def test_identifier_ciphertext_roundtrip_tamper_and_redacted_payload(monkeypatch):
    keys = _keys(monkeypatch)
    aad = b"tenant\0source\0person\0raw_identifier\0ssn\0full"
    nonce, ciphertext = encrypt_identifier(SAMPLE_SSN, key=keys.encryption_key, aad=aad)
    assert SAMPLE_SSN not in nonce and SAMPLE_SSN not in ciphertext
    assert decrypt_identifier(nonce, ciphertext, key=keys.encryption_key, aad=aad) == SAMPLE_SSN
    raw_ciphertext = bytearray(base64.b64decode(ciphertext))
    raw_ciphertext[-1] ^= 1
    flipped = base64.b64encode(bytes(raw_ciphertext)).decode("ascii")
    with pytest.raises(ValueError, match="authentication"):
        decrypt_identifier(nonce, flipped, key=keys.encryption_key, aad=aad)
    person = normalize(
        Person(record_id="a", identifier=SAMPLE_SSN, identifier_type="SSN", address="서울시 강남구 12")
    )
    payload = normalized_payload(person)
    encoded = json.dumps(payload)
    assert SAMPLE_SSN not in encoded
    assert person.identifier_assessment.normalized_key not in encoded
    assert payload["identifier"] is None
    assert person.record.address == "서울시 강남구 12"
    monkeypatch.delenv("PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY")
    with pytest.raises(ValueError, match="missing"):
        load_identifier_keys()


def test_migration_preserves_old_rows_and_new_rows_have_no_plaintext(fresh_db):
    import sqlalchemy as sa

    from pairclerk.repository import ingest_person, migrate

    legacy_marker = "LEGACY-PLAIN-IDENTIFIER"
    with fresh_db.begin() as conn:
        cluster = conn.execute(
            sa.text("INSERT INTO identity_cluster(tenant) VALUES ('experiment') RETURNING id")
        ).scalar_one()
        conn.execute(
            sa.text(
                "INSERT INTO person_record(tenant,source,external_id,cluster_id) "
                "VALUES ('experiment','synthetic','legacy',:cluster)"
            ),
            {"cluster": cluster},
        )
        conn.execute(
            sa.text(
                "INSERT INTO person_version(tenant,source,external_id,version,raw_payload,"
                "normalized_payload,normalization_version,raw_digest) VALUES "
                "('experiment','synthetic','legacy',1,CAST(:raw AS jsonb),CAST(:norm AS jsonb),'old','digest')"
            ),
            {"raw": json.dumps({"identifier": legacy_marker}), "norm": json.dumps({"identifier": legacy_marker})},
        )
        ingest_person(conn, Person(record_id="new", identifier=SAMPLE_SSN, identifier_type="SSN"))
        legacy = conn.execute(
            sa.text("SELECT raw_payload::text FROM person_version WHERE external_id='legacy'")
        ).scalar_one()
        assert legacy_marker in legacy
        current = conn.execute(
            sa.text(
                "SELECT raw_payload::text || normalized_payload::text FROM person_version "
                "WHERE external_id='new'"
            )
        ).scalar_one()
        assert SAMPLE_SSN not in current
        protected = conn.execute(
            sa.text(
                "SELECT type_code, value_form, equality_index IS NULL "
                "FROM identifier_protection WHERE external_id='new' AND purpose='raw_identifier'"
            )
        ).one()
        assert protected[0] == "ssn"
        assert protected[1] == "full"
        assert protected[2] is True
        partial = Person(
            record_id="partial",
            identifier="4821",
            identifier_type="SSN",
            identifier_form="partial_last4",
        )
        ingest_person(conn, partial)
        partial_index = conn.execute(
            sa.text(
                "SELECT equality_index FROM identifier_protection "
                "WHERE external_id='partial' AND purpose='comparison_key'"
            )
        ).scalar_one()
        assert partial_index is None
    applied = migrate(fresh_db.pairclerk_source_url)
    assert applied == []
    with fresh_db.begin() as conn:
        assert (
            conn.execute(
                sa.text("SELECT COUNT(*) FROM person_version WHERE external_id='legacy'")
            ).scalar_one()
            == 1
        )
