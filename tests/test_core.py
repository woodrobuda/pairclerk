import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from pairclerk.blocking import blocking_keys, generate_candidates
from pairclerk.calibration import calibrate
from pairclerk.compare import compare, compare_pair, edit_distance, initialize_parameters, prior
from pairclerk.config import ALGORITHM_VERSION, DEFAULT_CONFIG
from pairclerk.models import Candidate, Person
from pairclerk.normalize import address_parts, normalize, nysiis
from pairclerk.synthetic import generate


def person(first="William", last="Smith", **kwargs):
    return Person(
        record_id=kwargs.pop("record_id", "a"), given_name=first, family_name=last, **kwargs
    )


def test_edit_distance_handles_transpose_deletion_insert():
    assert edit_distance("SMART", "SMRAT") == 2
    assert edit_distance("SMITH", "SMIT") == 1
    assert edit_distance("", "ABC") == 3


def test_nicknames_edit_distance_and_optional_phonetics():
    a, b = normalize(person()), normalize(person("Bob", record_id="b"))
    # An unlicensed built-in crosswalk is deliberately absent; Bob/Robert is not inferred equivalent.
    assert any(
        c.comparison == "disagreement:different"
        for c in compare(normalize(person("Robert")), normalize(person("Bob", record_id="b")))
    )
    assert any(
        c.comparison == "partial:distance_1"
        for c in compare(a, normalize(person(last="Smit", record_id="b")))
    )
    assert nysiis("Smith")
    a = person("Alan", "Knight")
    b = person("Alan", "Naght", record_id="b")
    assert nysiis(a.family_name) == nysiis(b.family_name)
    on = any(c.comparison == "partial:phonetic" for c in compare(normalize(a), normalize(b)))
    assert on
    off = any(
        c.comparison == "partial:phonetic"
        for c in compare(normalize(a), normalize(b), replace(DEFAULT_CONFIG, use_nysiis=False))
    )
    assert not off


def test_exact_transposed_date_and_near_date_comparison():
    kwargs = {"date_of_birth": date(1980, 12, 6)}
    same = compare(normalize(person(**kwargs)), normalize(person(record_id="b", **kwargs)))
    transposed = compare(
        normalize(person(**kwargs)),
        normalize(person(record_id="b", date_of_birth=date(1980, 6, 12))),
    )
    near = compare(
        normalize(person(**kwargs)),
        normalize(person(record_id="b", date_of_birth=date(1980, 12, 5))),
    )
    assert any(c.comparison == "agreement:exact" for c in same)
    assert any(c.comparison == "partial:transposition" for c in transposed)
    assert any(c.comparison == "partial:distance_1" for c in near)


def test_missing_fields_have_no_fabricated_weight():
    result = compare(normalize(person(address="")), normalize(person(address="", record_id="b")))
    assert all(c.contribution is None and c.m_probability is None for c in result if c.missing)
    assert sum(c.missing for c in result) >= 1


def test_identifier_is_tenant_and_type_scoped_not_bare_numeric():
    a = normalize(person(identifier="001-A", identifier_type="EMPLOYER-A"))
    b = normalize(person(record_id="b", identifier="001-A", identifier_type="EMPLOYER-B"))
    assert a.identifier != b.identifier
    assert b.identifier[2] == "001-a"


def test_nysiis_birth_block_catches_day_month_swap():
    a = normalize(person(date_of_birth=date(1980, 12, 6)))
    b = normalize(person(record_id="b", date_of_birth=date(1980, 6, 12)))
    assert set(blocking_keys(a)) & set(blocking_keys(b))


def test_address_normalizes_road_direction_and_keeps_unit_separate():
    assert address_parts("123 North Road APT 8") == ("123", "N RD", "8")


def test_no_cross_tenant_candidates_and_label_merge():
    a = normalize(person(date_of_birth=date(1980, 12, 6)))
    b = normalize(person(record_id="b", date_of_birth=date(1980, 6, 12)))
    c = normalize(person(record_id="c", tenant="elsewhere", date_of_birth=date(1980, 12, 6)))
    candidates, failures = generate_candidates([a, b, c])
    assert set(candidates) == {("a", "b")}
    assert candidates[("a", "b")].labels
    assert not failures


def test_large_blocks_are_explicit_no_silent_truncation():
    records = [
        normalize(person("A", "SMITH", address="RD", postal_code="1", record_id=f"p{i}"))
        for i in range(60)
    ]
    _, failures = generate_candidates(records, cap=10)
    assert {"pass3_address", "pass5_name_token_hypothesis"} <= {item["pass"] for item in failures}
    assert all(item["reason"] == "oversized_block_partitioned" for item in failures)
    assert all(item["unbounded_pairs_emitted"] is False for item in failures)
    assert all(item["people_pending_review"] == 60 for item in failures)


def test_seed_generation_deterministic_true_pairs_duplicates_twins_and_households():
    a, b = generate(3123, 20, tenant="experiment"), generate(3123, 20, tenant="experiment")
    assert a.people == b.people and a.labels == b.labels
    assert len({p.record_id for p in a.people}) == len(a.people)
    assert {True, False} <= set(a.labels.values())
    assert any("t" in x for p in a.labels if a.labels[p] is False for x in p)
    assert sum(positive for positive in a.labels.values()) >= 20


def test_no_identifier_pair_can_still_be_blocked_and_scored():
    a = person(address="123 Road", postal_code="10000", date_of_birth=date(1935, 1, 1))
    b = person(
        record_id="b", address="123 Road", postal_code="10000", date_of_birth=date(1935, 1, 1)
    )
    candidates, _ = generate_candidates([normalize(a), normalize(b)])
    result = compare_pair(
        candidates[("a", "b")],
        {"a": normalize(a), "b": normalize(b)},
        initialize_parameters(DEFAULT_CONFIG),
        prior(1, 1),
    )
    assert result.raw_score > 0 and result.decision in {"review", "link_candidate"}
    assert result.algorithm_version == ALGORITHM_VERSION
    assert any(c.contribution is not None for c in result.contributions)


def test_calibration_smoothed_probabilities_sum_to_one_when_observed():
    d = generate(20, 30, tenant="experiment")
    by = {p.record_id: normalize(p) for p in d.people}
    config, stats = calibrate(
        [(compare(by[a], by[b]), label) for (a, b), label in d.labels.items()], DEFAULT_CONFIG
    )
    for field in config.FIELDS if hasattr(config, "FIELDS") else config.m_probabilities:
        assert sum(config.m_probabilities[field].values()) == pytest.approx(1)
        assert sum(config.u_probabilities[field].values()) == pytest.approx(1)
        assert all(0 < x < 1 for x in config.m_probabilities[field].values())
    assert stats["labeled"] == len(d.labels)


def test_automatic_linking_is_off():
    assert DEFAULT_CONFIG.automatic_linking is False


def test_initialization_requires_explicit_calibrate():
    try:
        compare_pair(
            Candidate("a", "b", set()),
            {"a": normalize(person()), "b": normalize(person(record_id="b"))},
            DEFAULT_CONFIG,
            0,
        )
    except ValueError as exc:
        assert "Calibrate" in str(exc)
    else:
        raise AssertionError("uncalibrated matcher unexpectedly scored")


def test_held_out_evaluation_reproduces_counts_and_preserves_false_splits():
    from pairclerk.evaluate import run

    kwargs = dict(
        train_seed=71234,
        eval_seed=842021,
        households=120,
        train_households=240,
        link_threshold=9.0,
        review_threshold=0.0,
    )
    result = run(**kwargs)
    counts = result["evaluation"]["counts"]
    assert result["automatic_linking_enabled"] is False
    assert result["automatic_merges_executed"] == counts["automatic_merges_executed"] == 0
    assert counts["gold_true_pairs"] == 140
    assert counts["gold_false_pairs"] == 634
    assert counts["evaluated_labeled_pairs_including_non_blocked"] == 774
    assert counts["true_link_and_review_candidates"] == 140
    assert counts["false_splits"] == 0
    assert counts["false_merges_executed"] == 0
    assert counts["false_review_candidates"] == 38
    assert counts["false_link_candidates_if_enabled"] == 0
    assert result == run(**kwargs)


def test_evaluation_reports_negative_twin_and_household_controls_from_metadata():
    from pairclerk.evaluate import run

    result = run(
        train_seed=71234,
        eval_seed=842021,
        households=120,
        train_households=240,
        link_threshold=9.0,
        review_threshold=0.0,
    )
    evaluation = result["evaluation"]
    assert evaluation["metrics"]["blocking_recall"] == 1.0
    assert evaluation["metrics"]["precision_link_and_review"] == pytest.approx(140 / 178)
    assert evaluation["metrics"]["recall_link_and_review"] == pytest.approx(1.0)
    assert evaluation["subgroup"]["twin_distinct"] == {
        "false_distinct_pairs": 144,
        "false_link_review_candidates": 38,
    }


def test_baseline_report_reproducible_and_calls_false_merges_executed_zero(tmp_path):
    from pairclerk.evaluate import write_baseline

    result = write_baseline(tmp_path / "evaluation.json")
    assert json.loads((tmp_path / "evaluation.json").read_text()) == result
    assert (tmp_path / "EVALUATION.md").read_text().count("False merge operations") == 1
    assert (
        "not calibrated outcome probabilities"
        in (Path(__file__).parent.parent / "README.md").read_text()
    )


def test_duplicate_external_ids_in_one_tenant_fail_instead_of_colliding():
    records = [
        normalize(person(record_id="same", source="alpha")),
        normalize(person(record_id="same", source="beta")),
    ]
    with pytest.raises(ValueError, match="unique"):
        generate_candidates(records)
