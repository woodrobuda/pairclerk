"""Author-written regressions for identifier quality. Not clinical assurance."""

import hashlib
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from pairclerk.blocking import blocking_keys
from pairclerk.compare import initialize_parameters, prior, score
from pairclerk.config import DEFAULT_CONFIG
from pairclerk.evidence_policy import POLICY_VERSION
from pairclerk.identifier_protection import (
    partial_identifier_lookup_token,
    scoped_blind_index,
)
from pairclerk.identifier_quality import TYPO_LEVEL_ENABLED, assess_identifier
from pairclerk.models import FieldContribution, Person
from pairclerk.normalize import normalize
from pairclerk.repository import evidence, normalized_payload, validate_runtime_configuration
from pairclerk.synthetic import generate

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_PATHS = (
    "docs/SAFETY_REGRESSIONS.md",
    "PROVENANCE.md",
    "docs/IDENTIFIER_SAFEGUARDS.md",
    "src/pairclerk/identifier_quality.py",
    "src/pairclerk/identifier_protection.py",
    "src/pairclerk/evidence_policy.py",
)


def person(**kwargs):
    values = {"record_id": "a", "given_name": "William", "family_name": "Smith"}
    values.update(kwargs)
    return Person(**values)


def score_pair(left, right, config=None, log_prior=None):
    from pairclerk.compare import compare_pair
    from pairclerk.models import Candidate

    by_id = {left.record_id: normalize(left), right.record_id: normalize(right)}
    return compare_pair(
        Candidate(left.record_id, right.record_id, {"pass1_protected_id"}),
        by_id,
        config or initialize_parameters(DEFAULT_CONFIG),
        prior(1, 10_000) if log_prior is None else log_prior,
    )


def hostile(config):
    """Inflate both agreement and partial identifier weights."""
    m = {field: dict(levels) for field, levels in config.m_probabilities.items()}
    u = {field: dict(levels) for field, levels in config.u_probabilities.items()}
    m["identifier"] = {"agreement": 1.0 - 2e-12, "partial": 1.0 - 2e-12, "disagreement": 1e-12}
    u["identifier"] = {"agreement": 1e-12, "partial": 1e-12, "disagreement": 1.0}
    return replace(config, m_probabilities=m, u_probabilities=u)


def test_required_safeguard_paths_fail_closed_when_missing():
    missing = [rel for rel in REQUIRED_PATHS if not (ROOT / rel).is_file()]
    if missing:
        pytest.fail("required safeguard path missing: " + ", ".join(missing))


def test_classification_is_idempotent_and_never_claims_authenticity():
    record = person(identifier="412-33-4455", identifier_type="SSN", identifier_verified=True)
    first, second = assess_identifier(record), assess_identifier(record)
    assert first == second
    assert first.authenticity_claimed is False
    assert first.quality_state == "verified_external"
    assert "verified_flag_not_ownership" in first.reason_codes
    assert first.public_dict()["authenticity_claimed"] is False
    assert first.public_dict()["ownership_claimed"] is False
    assert "normalized_key" not in first.public_dict()
    assert first.normalized_key not in json.dumps(first.public_dict())


@pytest.mark.parametrize(
    "value",
    [
        "1",
        "7",
        "0",
        "00",
        "0000",
        "1111",
        "111111111",
        "999999999",
        "1234",
        "123456789",
        "000-00-0000",
        "999-99-9999",
        "123-45-6789",
        "aaaaaaaa",
        "n/a",
        "unknown",
        "test",
        "xxx",
        "abc",
        "666-12-3456",
    ],
)
def test_junk_placeholder_and_one_digit_identifiers_add_no_positive_evidence(value):
    left = person(identifier=value, identifier_type="SSN")
    right = person(record_id="b", identifier=value, identifier_type="SSN")
    normal = score_pair(left, right)
    found = next(item for item in normal.contributions if item.field == "identifier")
    assert found.comparison != "agreement"
    assert found.non_scoring is True
    assert found.contribution is None
    assert normal.decision != "link_candidate"
    assert "identifier_namespace" not in normal.diagnostics["independent_support_classes"]
    assert left.identifier == value
    disguised = score_pair(left, right, hostile(initialize_parameters(DEFAULT_CONFIG)), log_prior=50)
    again = next(item for item in disguised.contributions if item.field == "identifier")
    assert again.contribution is None
    assert disguised.decision != "link_candidate"
    assert disguised.diagnostics["support"] >= 0
    assert "normalized_key" not in json.dumps(disguised.diagnostics)
    assert value not in json.dumps(disguised.diagnostics["availability"])


def test_scored_short_identifier_cap_cannot_become_positive():
    config = hostile(initialize_parameters(DEFAULT_CONFIG))
    item = FieldContribution(
        "identifier",
        "partial",
        hypothesis="short qualified token only; cannot auto-link alone",
    )
    score([item], config, 0.0)
    assert item.contribution < 0


def test_length_alone_is_not_identifier_strength():
    left = person(identifier="abcdefgh", identifier_type="LEGACY")
    right = person(record_id="b", identifier="abcdefgh", identifier_type="LEGACY")
    result = score_pair(left, right)
    found = next(item for item in result.contributions if item.field == "identifier")
    assert found.outcome == "weak_identifier_non_scoring"
    assert found.contribution is None
    assert found.comparison != "agreement"
    assert normalize(left).identifier is None
    assert left.identifier == "abcdefgh"


def test_full_and_partial_identifiers_are_distinct_outcomes():
    full = assess_identifier(person(identifier="412334455", identifier_type="SSN"))
    coerced = assess_identifier(
        person(identifier="4821", identifier_type="SSN", identifier_form="full")
    )
    labeled = assess_identifier(
        person(identifier="4821", identifier_type="SSN", identifier_form="partial_last4")
    )
    assert full.value_form == "full"
    assert full.quality_state == "structurally_valid_unverified"
    assert full.block_exact is True
    assert coerced.value_form == "partial_last4"
    assert "coerced_partial_not_full" in coerced.reason_codes
    assert labeled.value_form == "partial_last4"
    assert coerced.block_exact is False and labeled.block_exact is False
    pair = score_pair(
        person(identifier="4821", identifier_type="SSN"),
        person(record_id="b", identifier="4821", identifier_type="SSN"),
    )
    found = next(item for item in pair.contributions if item.field == "identifier")
    assert found.outcome == "partial_overlap"
    assert found.contribution is None
    assert pair.decision != "link_candidate"
    strong = score_pair(
        person(given_name="William", family_name="Smith", identifier="412-33-4455", identifier_type="SSN"),
        person(
            record_id="b",
            given_name="Robert",
            family_name="Zielinski",
            identifier="412334455",
            identifier_type="SOCIAL_SECURITY",
        ),
    )
    agreed = next(item for item in strong.contributions if item.field == "identifier")
    assert agreed.outcome == "strong_agree"
    assert agreed.comparison == "agreement"
    assert "format_not_authenticity" in agreed.hypothesis
    assert strong.decision != "link_candidate"
    assert strong.diagnostics["thin_evidence"] is True


def test_missing_identifier_is_neutral_and_person_remains_matchable():
    left = person(
        address="123 Road",
        postal_code="10000",
        date_of_birth=date(1935, 1, 2),
        city="Exampleton",
    )
    right = person(
        record_id="b",
        address="123 Road",
        postal_code="10000",
        date_of_birth=date(1935, 1, 2),
        city="Exampleton",
    )
    result = score_pair(left, right)
    found = next(item for item in result.contributions if item.field == "identifier")
    assert found.missing is True
    assert found.outcome == "missing_neutral"
    assert found.contribution is None
    assert result.decision in {"review", "link_candidate"}
    assert result.diagnostics["availability"]["identifier"]["state"] == "missing_neutral"


def test_unicode_identifiers_keep_source_text_and_do_not_collapse_when_empty():
    cjk_left = person(identifier="李明-00042", identifier_type="SYNTHETIC")
    cjk_right = person(record_id="b", identifier="王明-00042", identifier_type="SYNTHETIC")
    compared = score_pair(cjk_left, cjk_right)
    assert cjk_left.identifier == "李明-00042"
    assert cjk_right.identifier == "王明-00042"
    assert next(item for item in compared.contributions if item.field == "identifier").comparison != "agreement"
    empty_left = person(identifier="\u200b\u200b", identifier_type="SSN")
    empty_right = person(record_id="b", identifier="\ufeff\u00ad", identifier_type="SSN")
    emptied = score_pair(empty_left, empty_right)
    assert empty_left.identifier == "\u200b\u200b"
    assert empty_right.identifier == "\ufeff\u00ad"
    missing = next(item for item in emptied.contributions if item.field == "identifier")
    assert missing.outcome == "missing_neutral"
    assert missing.comparison != "agreement"
    fullwidth = "".join(
        chr(ord(character) + 0xFEE0) if character.isascii() and character.isalnum() else character
        for character in "SYN-00042"
    )
    folded = score_pair(
        person(identifier="SYN-00042", identifier_type="SYNTHETIC"),
        person(record_id="b", identifier=fullwidth, identifier_type="SYNTHETIC"),
    )
    assert next(item for item in folded.contributions if item.field == "identifier").comparison != "agreement"


def test_issuer_collision_is_not_agreement_and_partials_are_not_blocking_keys():
    left = person(
        identifier="MRN-10001",
        identifier_type="MRN",
        identifier_system="https://a.example/mrn",
    )
    right = person(
        record_id="b",
        identifier="MRN-10001",
        identifier_type="MRN",
        identifier_system="https://b.example/mrn",
    )
    result = score_pair(left, right)
    found = next(item for item in result.contributions if item.field == "identifier")
    assert found.outcome == "namespace_mismatch"
    assert found.contribution is None
    assert set(blocking_keys(normalize(left))).isdisjoint(blocking_keys(normalize(right)))
    junk = normalize(person(identifier="0000", identifier_type="SSN"))
    assert junk.record.identifier == "0000"
    assert "pass1_protected_id" not in {label for label, _key in blocking_keys(junk)}
    assert junk.identifier is None


def test_different_mrns_are_not_a_blanket_veto():
    shared = dict(
        given_name="William",
        family_name="Smith",
        date_of_birth=date(1980, 4, 4),
        address="123 Road",
        city="Exampleton",
        postal_code="10000",
        sex="F",
    )
    missing = score_pair(person(**shared), person(record_id="b", **shared))
    differed = score_pair(
        person(identifier="MRN-10001", identifier_type="MRN", identifier_system="https://a.example/mrn", **shared),
        person(
            record_id="b",
            identifier="MRN-20002",
            identifier_type="MRN",
            identifier_system="https://a.example/mrn",
            **shared,
        ),
    )
    found = next(item for item in differed.contributions if item.field == "identifier")
    assert found.outcome == "mrn_difference_not_blanket_veto"
    assert found.contribution == 0
    assert differed.raw_score == pytest.approx(missing.raw_score)
    assert differed.decision == missing.decision
    assert differed.diagnostics["mrn_difference_not_blanket_veto"] is True
    assert differed.diagnostics["hard_identifier_conflict"] is False
    assert differed.automatic_linking_enabled is False


def test_contradictory_government_identifiers_are_not_positive_support():
    config = initialize_parameters(replace(DEFAULT_CONFIG, link_threshold=-100, review_threshold=-200))
    shared = dict(
        given_name="William",
        family_name="Smith",
        date_of_birth=date(1980, 4, 4),
        address="123 Road",
        city="Exampleton",
        postal_code="10000",
    )
    missing = score_pair(person(**shared), person(record_id="b", **shared), config, log_prior=100)
    conflict = score_pair(
        person(identifier="412334455", identifier_type="SSN", **shared),
        person(record_id="b", identifier="400224455", identifier_type="SSN", **shared),
        config,
        log_prior=100,
    )
    found = next(item for item in conflict.contributions if item.field == "identifier")
    assert found.outcome == "hard_disagree"
    assert found.contribution < 0
    assert conflict.diagnostics["hard_identifier_conflict"] is True
    assert conflict.decision != "link_candidate"
    assert missing.decision == "link_candidate"
    assert conflict.diagnostics["support"] == pytest.approx(missing.diagnostics["support"])
    assert conflict.diagnostics["contradiction"] < 0
    absolute_mass = conflict.diagnostics["support"] + abs(conflict.diagnostics["contradiction"])
    assert conflict.diagnostics["support"] != pytest.approx(absolute_mass)
    near = score_pair(
        person(identifier="412334455", identifier_type="SSN"),
        person(record_id="b", identifier="412334456", identifier_type="SSN"),
    )
    typo = next(item for item in near.contributions if item.field == "identifier")
    assert TYPO_LEVEL_ENABLED is False
    assert typo.outcome == "typo_candidate_disabled"
    assert typo.contribution is None


def test_household_and_twin_like_patterns_cannot_link():
    config = initialize_parameters(replace(DEFAULT_CONFIG, link_threshold=-100, review_threshold=-200))
    twin = score_pair(
        person(
            given_name="William",
            family_name="Smith",
            date_of_birth=date(1980, 4, 4),
            address="123 Road",
            city="Exampleton",
        ),
        person(
            record_id="b",
            given_name="Wallace",
            family_name="Smith",
            date_of_birth=date(1980, 4, 4),
            address="123 Road",
            city="Exampleton",
        ),
        config,
        log_prior=100,
    )
    assert twin.diagnostics["twin_like"] is True
    assert twin.decision != "link_candidate"
    household = score_pair(
        person(given_name="William", family_name="Smith", address="123 Road", city="Exampleton"),
        person(
            record_id="b",
            given_name="Patricia",
            family_name="Smith",
            address="123 Road",
            city="Exampleton",
        ),
        config,
        log_prior=100,
    )
    assert household.diagnostics["household_ambiguity"] is True
    assert household.decision != "link_candidate"
    assert twin.automatic_linking_enabled is False
    assert household.route == "no_automatic_execution"


def test_correlated_names_are_one_class_and_scores_are_not_renormalized():
    config = initialize_parameters(replace(DEFAULT_CONFIG, link_threshold=-100, review_threshold=-200))
    names_only = score_pair(
        person(given_name="William", family_name="Smith"),
        person(record_id="b", given_name="William", family_name="Smith"),
        config,
        log_prior=40,
    )
    assert names_only.diagnostics["independent_support_classes"] == ["name_identity"]
    assert names_only.diagnostics["thin_evidence"] is True
    assert names_only.decision != "link_candidate"
    diverse = score_pair(
        person(given_name="William", family_name="Smith", date_of_birth=date(1980, 4, 4)),
        person(record_id="b", given_name="William", family_name="Smith", date_of_birth=date(1980, 4, 4)),
        config,
        log_prior=40,
    )
    assert diverse.diagnostics["independent_class_count"] >= 2
    assert diverse.decision == "link_candidate"
    assert diverse.automatic_linking_enabled is False
    included = [item.contribution for item in diverse.contributions if item.contribution]
    assert diverse.raw_score == pytest.approx(40 + sum(included))
    assert diverse.calibrated_probability is None
    assert diverse.score_scale == "uncalibrated_log_odds"
    assert diverse.raw_score != pytest.approx(sum(included) / len(included))
    assert diverse.diagnostics["policy_version"] == POLICY_VERSION


def test_synthetic_scoped_identifiers_keep_the_baseline_tuple():
    dataset = generate(1, 1)
    record = dataset.people[0]
    normalized = normalize(record)
    assert normalized.identifier == (
        record.tenant,
        record.identifier_type.strip().upper(),
        record.identifier.strip().casefold(),
    )
    assert normalized.identifier_assessment.block_exact is True
    assert normalized.identifier_assessment.authenticity_claimed is False
    assert record.identifier == normalized.record.identifier


def test_new_evidence_omits_identifier_values():
    sample_id = "SYN-KEEP-RAW-77"
    record = person(identifier=sample_id, identifier_type="SYNTHETIC")
    other = person(record_id="b", identifier=sample_id, identifier_type="SYNTHETIC")
    result = score_pair(record, other)
    published = evidence(result)
    encoded = json.dumps(published)
    assert sample_id not in encoded
    assert sample_id.casefold() not in encoded
    payload = normalized_payload(normalize(record))
    assert sample_id.casefold() not in json.dumps(payload["identifier_quality"])
    assert record.identifier == sample_id


def test_no_race_or_ethnicity_fields_and_automatic_linking_stays_off(monkeypatch):
    assert {"race", "ethnicity", "ethnic_group"}.isdisjoint(Person.model_fields)
    assert DEFAULT_CONFIG.automatic_linking is False
    result = score_pair(
        person(identifier="412334455", identifier_type="SSN"),
        person(record_id="b", identifier="412334455", identifier_type="SSN"),
        replace(initialize_parameters(DEFAULT_CONFIG), automatic_linking=True),
    )
    assert result.automatic_linking_enabled is False
    monkeypatch.setenv("PAIRCLERK_AUTOMATIC_LINKING", "true")
    with pytest.raises(ValueError, match="Automatic linking"):
        validate_runtime_configuration()


def test_cli_rejects_automatic_linking_configuration(monkeypatch):
    from pairclerk.cli import main

    monkeypatch.setattr("sys.argv", ["pairclerk", "--help"])
    with pytest.raises(SystemExit) as help_exit:
        main()
    assert help_exit.value.code == 0
    monkeypatch.setattr("sys.argv", ["pairclerk", "manifest"])
    monkeypatch.setenv("PAIRCLERK_AUTOMATIC_LINKING", "1")
    with pytest.raises(SystemExit, match="Automatic linking"):
        main()


def test_partial_identifier_lookup_requires_a_distinct_keyed_scope():
    sample = "ZQ-PARTIAL-SAMPLE-9"
    full_key = bytes(range(32))
    partial_key = bytes(range(32, 64))
    with pytest.raises(ValueError, match="too short"):
        scoped_blind_index(sample, key=b"", scope="partial-last4")
    with pytest.raises(ValueError, match="distinct"):
        partial_identifier_lookup_token(sample, partial_key=full_key, full_key=full_key)
    token = partial_identifier_lookup_token(sample, partial_key=partial_key, full_key=full_key)
    assert token != hashlib.sha256(sample.encode()).hexdigest()
    assert token != scoped_blind_index(sample, key=full_key, scope="full-id")
    assert sample not in token
    try:
        partial_identifier_lookup_token(sample, partial_key=b"short", full_key=full_key)
    except ValueError as exc:
        assert sample not in str(exc)
    else:
        pytest.fail("short partial key did not fail closed")
