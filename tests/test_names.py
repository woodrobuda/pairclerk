from dataclasses import replace
from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import ProgrammingError

from pairclerk.blocking import generate_candidates
from pairclerk.compare import compare, compare_pair, initialize_parameters
from pairclerk.config import DEFAULT_CONFIG
from pairclerk.evaluate import name_pattern_metrics
from pairclerk.evidence_tables import EvidenceTable, TableMetadata, validate_table
from pairclerk.models import NameObservation, Person
from pairclerk.normalize import name_variants, normalize
from pairclerk.synthetic import generate_name_patterns


@pytest.mark.parametrize(
    "pattern", ["unicode_forms", "token_boundary_hypothesis", "order_hypothesis"]
)
def test_supported_name_pattern_has_weak_explanation(pattern):
    data = generate_name_patterns()
    by = {p.record_id: p for p in data.people}
    pair = next(
        pair
        for pair, truth in data.labels.items()
        if truth and all(by[k].scenario == pattern for k in pair)
    )
    a, b = (normalize(by[k]) for k in pair)
    if pattern != "unicode_forms":
        assert any(c.hypothesis and c.comparison.startswith("partial") for c in compare(a, b))
    assert a.record.given_name == by[pair[0]].given_name
    assert a.name_history[0].given[0] == by[pair[0]].given_name


def test_preserved_alias_history_and_multiple_reversible_parses():
    alias = (NameObservation("María", "De León", "nickname", provenance="registration:2"),)
    p = Person(record_id="strat-a", given_name="María-Ana", family_name="De León")
    n = normalize(
        p,
        observations=(
            NameObservation(p.given_name, p.family_name, provenance="registration:1"),
            *alias,
        ),
    )
    assert n.record.given_name == "María-Ana"
    assert len(n.name_keys) > 3
    assert all("hypothesis" in v.kind or v.kind == "declared" for v in n.name_keys[1:])
    assert all(v.provenance.startswith("registration:") for v in n.name_keys)


def test_configured_not_culture_driven_suffix_and_transliteration():
    obs = NameObservation("test", "novak", provenance="test")
    assert len(name_variants(obs)) == 3
    cfg = replace(DEFAULT_CONFIG, name_suffixes=(("novak", "novakova", "configured example only"),))
    assert any(p.kind == "configured_suffix_hypothesis" for p in name_variants(obs, cfg))


def test_alias_is_a_scored_level_against_observed_alias_history():
    a = normalize(Person(record_id="a", given_name="Elizabeth", family_name="Martin"))
    b = normalize(
        Person(record_id="b", given_name="Liz", family_name="Martin"),
        observations=(NameObservation("Liz", "Martin", "nickname", provenance="variant:observed"),),
    )
    assert all(
        c.field != "given_name" or c.comparison == "disagreement:different" for c in compare(a, b)
    )
    assert all(v.name_history[0].given[0] == "Liz" for v in [b])


def test_identity_hypothesis_cannot_link_alone_or_override_disagreement():
    a = normalize(Person(record_id="a", given_name="one", family_name="name"))
    b = normalize(Person(record_id="b", given_name="name", family_name="one"))
    candidates, _ = generate_candidates([a, b])
    result = compare_pair(
        next(iter(candidates.values())),
        {"a": a, "b": b},
        initialize_parameters(replace(DEFAULT_CONFIG, link_threshold=-100)),
        0,
    )
    assert all(
        c.contribution is None or c.contribution < 5 for c in result.contributions if c.hypothesis
    )
    # only explicit review merge invokes mutation; this flow isn't an auto-linker.
    assert result.route == "no_automatic_execution"


def test_name_stratified_generator_and_metric_conservation():
    dataset = generate_name_patterns(seed=123)
    assert len({p.record_id for p in dataset.people}) == len(dataset.people)
    result = name_pattern_metrics(dataset)
    assert result["records"] == len(dataset.people)
    assert {
        "unicode_forms",
        "token_boundary_hypothesis",
        "order_hypothesis",
        "alias_history",
        "unrelated_name_control",
        "distinct_shared_token_control",
    } <= set(result["strata"])
    assert result["false_merges_executed"] == 0


def test_alias_observed_verbatim_and_history_is_immutable(fresh_db):
    from pairclerk.repository import ingest_name_observation, ingest_person

    with fresh_db.begin() as conn:
        ingest_person(conn, Person(record_id="unicode", given_name="María", family_name="De León"))
        ingest_name_observation(
            conn,
            "experiment",
            "synthetic",
            "unicode",
            NameObservation("María", "De León", provenance="fixture:1"),
        )
        ingest_name_observation(
            conn,
            "experiment",
            "synthetic",
            "unicode",
            NameObservation("Mary", "De Leon", "nickname", provenance="fixture:2"),
        )
        rows = conn.execute(
            sa.text("SELECT text,use,provenance FROM person_name_observation ORDER BY sequence")
        ).all()
        assert rows[0].text == "María De León" and rows[2].use == "nickname"
        with pytest.raises(ProgrammingError), conn.begin_nested():
            conn.execute(sa.text("UPDATE person_name_observation SET text='rewritten'"))


def test_uncleared_nickname_tables_rejected_not_bundled():
    metadata = TableMetadata(
        "nickname",
        "not imported",
        "unresolved",
        "",
        "unclear",
        ("false alias equivalences",),
        date.today(),
    )
    with pytest.raises(ValueError, match="resolved SPDX"):
        validate_table(EvidenceTable(metadata, (("A", "B"),)))


def test_u_probability_sample_checks_negative_population_full_roadmap():
    """u uses all classes rather than defaults to blocked-only agreement-heavy pairs."""
    from pairclerk.calibration import calibrate_representative

    positive = compare(
        normalize(Person(record_id="a", given_name="A", family_name="B")),
        normalize(Person(record_id="b", given_name="A", family_name="B")),
    )
    negative = compare(
        normalize(Person(record_id="a", given_name="A", family_name="B")),
        normalize(Person(record_id="b", given_name="Z", family_name="Y")),
    )
    known_a = [[c for c in positive if c.field == "given_name"]]
    with pytest.raises(ValueError):
        calibrate_representative(known_a, [], DEFAULT_CONFIG)
    cfg, metadata = calibrate_representative([positive], [negative], DEFAULT_CONFIG)
    assert cfg.u_probabilities["given_name"]["disagreement"] > 0.001
    assert metadata["method"] == "labeled_m_plus_stratified_representative_non_matches_for_u"
