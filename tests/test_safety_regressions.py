from copy import deepcopy
from dataclasses import replace

import pytest
import sqlalchemy as sa

from pairclerk.compare import compare_pair, initialize_parameters, prior
from pairclerk.config import DEFAULT_CONFIG
from pairclerk.models import Candidate, Person
from pairclerk.normalize import normalize


def score_pair(left, right, config=None, log_prior=None):
    by_id = {left.record_id: normalize(left), right.record_id: normalize(right)}
    return compare_pair(
        Candidate(left.record_id, right.record_id, {"pass1_protected_id"}),
        by_id,
        config or initialize_parameters(DEFAULT_CONFIG),
        prior(1, 10_000) if log_prior is None else log_prior,
    )


def overweight(config, field, level):
    """Future calibrations can produce large weak weights; eligibility still forbids a link."""
    m, u = deepcopy(config.m_probabilities), deepcopy(config.u_probabilities)
    m[field] = {"agreement": 1e-12, "partial": 1e-12, "disagreement": 1e-12}
    u[field] = {"agreement": 1e-12, "partial": 1e-12, "disagreement": 1.0}
    m[field][level] = 1.0 - 2e-12
    u[field][level] = 1e-12
    return replace(config, m_probabilities=m, u_probabilities=u)


def test_sex_only_agreement_never_produces_high_or_linkable_result():
    left = Person(record_id="a", given_name="William", family_name="Ainsworth", sex="F")
    right = Person(record_id="b", given_name="Robert", family_name="Zielinski", sex="F")
    normal = score_pair(left, right)
    assert normal.raw_score < DEFAULT_CONFIG.link_threshold
    assert normal.decision == "non_match"

    config = overweight(initialize_parameters(DEFAULT_CONFIG), "sex", "agreement")
    disguised = score_pair(left, right, config, log_prior=3.0)
    assert disguised.contributions[-1].contribution < 0.4
    assert disguised.raw_score < config.link_threshold
    assert disguised.decision != "link_candidate"
    assert disguised.route == "no_automatic_execution"


@pytest.mark.parametrize("value", ["", " ", "\t", "1", "7", "x", "12", "abc"])
def test_blank_or_short_identifier_has_little_weight_and_never_links_alone(value):
    left = Person(record_id="a", identifier_type="legacy", identifier=value)
    right = Person(record_id="b", identifier_type="legacy", identifier=value)
    normal = score_pair(left, right)
    id_contribution = next(c for c in normal.contributions if c.field == "identifier")
    assert id_contribution.comparison != "agreement"
    assert normal.raw_score < DEFAULT_CONFIG.link_threshold
    assert normal.decision != "link_candidate"
    if value.strip():
        assert id_contribution.comparison == "partial"
        assert id_contribution.non_scoring is True
        assert id_contribution.contribution is None
        config = overweight(initialize_parameters(DEFAULT_CONFIG), "identifier", "partial")
        disguised = score_pair(left, right, config, log_prior=3.0)
        assert disguised.contributions[0].non_scoring is True
        assert disguised.contributions[0].contribution is None
        assert disguised.decision != "link_candidate"


def test_only_weak_identifier_and_sex_never_becomes_link_candidate():
    config = initialize_parameters(
        replace(DEFAULT_CONFIG, link_threshold=-100, review_threshold=-200)
    )
    left = Person(
        record_id="a",
        given_name="William",
        family_name="Ainsworth",
        sex="F",
        identifier="1",
        identifier_type="legacy",
    )
    right = Person(
        record_id="b",
        given_name="Robert",
        family_name="Zielinski",
        sex="F",
        identifier="1",
        identifier_type="legacy",
    )
    result = score_pair(left, right, config, log_prior=100)
    assert result.decision != "link_candidate"


@pytest.mark.parametrize("value", ["", " ", "\t"])
def test_mutual_missing_values_are_neutral_not_agreement(value):
    result = score_pair(
        Person(record_id="a", given_name=value, family_name=value, sex=value),
        Person(record_id="b", given_name=value, family_name=value, sex=value),
    )
    assert {c.field for c in result.contributions if c.missing} == {
        "identifier",
        "birth_date",
        "given_name",
        "family_name",
        "address",
        "city",
        "postal_code",
        "sex",
    }
    assert all(c.contribution is None for c in result.contributions if c.missing)
    assert all(c.comparison != "agreement" for c in result.contributions)


@pytest.mark.parametrize(
    "given,family,other",
    [
        ("李", "伟", "王伟"),
        ("山田", "太郎", "中田太郎"),
        ("Анна", "Смирнова", "Петрова"),
        ("김", "민수", "民秀"),
        ("李", "梅", "梅梅"),
    ],
)
def test_non_latin_keys_preserve_distinct_names_and_do_not_claim_exact_match(given, family, other):
    left = normalize(Person(record_id="a", given_name=given, family_name=family))
    right = normalize(Person(record_id="b", given_name=given, family_name=other))
    assert left.family_name and right.family_name
    assert left.family_name != right.family_name
    assert any(ord(character) > 127 for character in left.family_name + right.family_name)
    assert any(
        c.field == "family_name" and c.comparison.startswith("disagreement")
        for c in score_pair(left.record, right.record).contributions
    )


@pytest.mark.parametrize(
    "name", ["PAIRCLERK_API_KEY", "PAIRCLERK_PROVIDER_API_KEY", "PAIRCLERK_EVIDENCE_TABLE_REGISTRY"]
)
def test_blank_api_key_or_config_is_never_valid(monkeypatch, name):
    from pairclerk.repository import validate_runtime_configuration

    for value in ("", " ", " \n\t "):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=r"(?i)blank"):
            validate_runtime_configuration()


def test_missing_runtime_or_calibration_configuration_is_rejected(monkeypatch, capsys):
    from pairclerk.calibration import calibrate_representative
    from pairclerk.cli import main

    monkeypatch.delenv("PAIRCLERK_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["pairclerk", "migrate"])
    with pytest.raises(SystemExit) as caught:
        main()
    assert caught.value.code == 2
    assert "transport_unsupported_url" in capsys.readouterr().err
    with pytest.raises(ValueError, match="required"):
        calibrate_representative([], [], DEFAULT_CONFIG)
    with pytest.raises(ValueError, match="Calibrate"):
        score_pair(Person(record_id="a"), Person(record_id="b"), DEFAULT_CONFIG)
    assert DEFAULT_CONFIG.automatic_linking is False


def make_review(conn, left, right):
    from pairclerk.repository import persist_match_run

    result = score_pair(
        Person(record_id=left, given_name="Review", family_name="Subject"),
        Person(record_id=right, given_name="Review", family_name="Subject"),
        initialize_parameters(replace(DEFAULT_CONFIG, link_threshold=100)),
    )
    assert result.decision == "review"
    persist_match_run(conn, "experiment", [result], candidate_count=1)
    return conn.execute(
        sa.text(
            "SELECT r.id FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id "
            "WHERE c.left_external_id=:left AND c.right_external_id=:right AND r.state='open'"
        ),
        {"left": left, "right": right},
    ).scalar_one()


def test_transitive_cluster_merge_requires_fresh_review_and_failed_merge_rolls_back(fresh_db):
    from pairclerk.repository import ingest_person, open_reviews, review_merge
    from pairclerk.workflow import review_chain_guard

    with fresh_db.begin() as conn:
        for record in "abc":
            ingest_person(conn, Person(record_id=record))
        review_merge(
            conn, "experiment", make_review(conn, "a", "b"), "reviewer", "independent review"
        )
        stale_review = make_review(conn, "a", "c")
        with pytest.raises(ValueError, match="Stale transitive evidence"), conn.begin_nested():
            review_merge(conn, "experiment", stale_review, "reviewer", "stale pair must not chain")
        assert (
            conn.execute(
                sa.text("SELECT state FROM review_task WHERE id=:id"), {"id": stale_review}
            ).scalar_one()
            == "open"
        )
        assert len(open_reviews(conn, "experiment")) == 1
        with pytest.raises(ValueError, match="Fresh whole-cluster re-review"), conn.begin_nested():
            review_chain_guard(conn, "experiment", "synthetic", "a", "synthetic", "c")
        assert conn.execute(sa.text("SELECT COUNT(*) FROM merge_edge")).scalar_one() == 1
        assert conn.execute(sa.text("SELECT COUNT(*) FROM person_record")).scalar_one() == 3


def test_fresh_singleton_pair_can_be_reviewer_authorized(fresh_db):
    from pairclerk.repository import ingest_person, review_merge

    with fresh_db.begin() as conn:
        for record in ("a", "b"):
            ingest_person(conn, Person(record_id=record))
        edge = review_merge(conn, "experiment", make_review(conn, "a", "b"), "reviewer", "explicit")
        assert (
            conn.execute(
                sa.text("SELECT COUNT(DISTINCT cluster_id) FROM person_record")
            ).scalar_one()
            == 1
        )
        assert edge > 0


def test_unmerge_destination_is_limited_to_original_edge(fresh_db):
    from pairclerk.repository import ingest_person, review_merge, unmerge

    with fresh_db.begin() as conn:
        for record in ("a", "b", "other"):
            ingest_person(conn, Person(record_id=record))
        edge = review_merge(conn, "experiment", make_review(conn, "a", "b"), "reviewer", "explicit")
        unrelated = conn.execute(
            sa.text("SELECT cluster_id FROM person_record WHERE external_id='other'")
        ).scalar_one()
        with pytest.raises(ValueError, match="original merge edge"), conn.begin_nested():
            unmerge(
                conn,
                "experiment",
                edge,
                "reviewer",
                "bad destination",
                [{"source": "synthetic", "external_id": "a", "cluster_id": unrelated}],
            )
        assert conn.execute(sa.text("SELECT COUNT(*) FROM merge_edge")).scalar_one() == 1


def test_blank_name_provenance_is_rejected():
    from pydantic import ValidationError

    from pairclerk.models import NameObservation

    with pytest.raises(ValidationError):
        NameObservation("Name", "", provenance="   ")
