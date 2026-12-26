"""Difficult-case denominators for seeded synthetic data.

Candidate retrieval, all-pair scoring, and review labels are separate counts.
Executed links stay zero. All-pair scoring is not operational candidate recall.
"""

from __future__ import annotations

import json
from pathlib import Path

from .adversarial import (
    ADVERSARIAL_SEED,
    ADVERSARIAL_SOURCE,
    ADVERSARIAL_TENANT,
    generate_adversarial,
)
from .advisory import simulated_contract_matrix
from .blocking import generate_candidates
from .compare import compare_pair, initialize_parameters, prior
from .config import DEFAULT_CONFIG
from .evaluate import run
from .models import Candidate
from .normalize import normalize
from .synthetic import generate

TRAIN_SEED = 71234
TRAIN_HOUSEHOLDS = 240
EVAL_SEED = 842021
EVAL_HOUSEHOLDS = 120
CANDIDATE_CAP = 25
LEGACY_FIXTURES = ("none (synthetic-only public release)",)


def household_prefix(record_id: str) -> str:
    parts = record_id.split("-")
    if parts and parts[0].startswith("s") and len(parts) >= 2:
        return "-".join(parts[:2])
    return record_id


def disjoint_splits(*datasets: tuple[list, dict]) -> dict:
    """Person ids and household prefixes must not cross these manufactured splits."""
    id_sets = []
    prefix_sets = []
    for people, _labels in datasets:
        ids = {person.record_id for person in people}
        prefixes = {household_prefix(person.record_id) for person in people}
        id_sets.append(ids)
        prefix_sets.append(prefixes)
    id_overlap = set()
    prefix_overlap = set()
    for index, ids in enumerate(id_sets):
        for other in id_sets[index + 1 :]:
            id_overlap |= ids & other
    for index, prefixes in enumerate(prefix_sets):
        for other in prefix_sets[index + 1 :]:
            prefix_overlap |= prefixes & other
    return {
        "person_id_overlap": sorted(id_overlap),
        "household_prefix_overlap": sorted(prefix_overlap),
        "disjoint": not id_overlap and not prefix_overlap,
    }


def _true_pairs(labels: dict) -> set[tuple[str, str]]:
    return {pair for pair, gold in labels.items() if gold}


def retrieval_summary(people: list, labels: dict, *, cap: int = CANDIDATE_CAP) -> dict:
    normalized = [normalize(person) for person in people]
    candidates, failures = generate_candidates(normalized, cap)
    truth = _true_pairs(labels)
    retrieved = truth & set(candidates)
    return {
        "absent_from_candidate_generator": len(truth - retrieved),
        "candidate_cap": cap,
        "candidate_pairs_emitted": len(candidates),
        "gold_true_pairs": len(truth),
        "is_operational_candidate_recall": True,
        "retrieved_by_candidate_generator": len(retrieved),
        "skipped_blocks": failures,
    }


def _case_rows(people: list, labels: dict, cases: dict[str, tuple[str, str]]) -> list[dict]:
    normalized = [normalize(person) for person in people]
    by_id = {person.record.record_id: person for person in normalized}
    candidates, failures = generate_candidates(normalized, CANDIDATE_CAP)
    config = initialize_parameters(DEFAULT_CONFIG)
    odds = prior(1, 10_000)
    skipped = {item["pass"] for item in failures}
    rows = []
    for name, pair in sorted(cases.items()):
        candidate = candidates.get(pair)
        in_generator = candidate is not None
        if candidate is None:
            candidate = Candidate(pair[0], pair[1], set())
        result = compare_pair(candidate, by_id, config, odds)
        identifier = next(item for item in result.contributions if item.field == "identifier")
        rows.append(
            {
                "all_pair_decision": result.decision,
                "all_pair_scoring_is_operational_candidate_recall": False,
                "automatic_linking_enabled": result.automatic_linking_enabled,
                "case": name,
                "executed_link": False,
                "gold": labels[pair],
                "household_ambiguity": bool(result.diagnostics["household_ambiguity"]),
                "identifier_non_scoring": identifier.non_scoring,
                "identifier_outcome": identifier.outcome,
                "blocking_labels": sorted(candidate.labels) if in_generator else [],
                "in_candidate_generator": in_generator,
                "route": result.route,
                "skipped_block_applies": (not in_generator) and bool(skipped),
                "twin_like": bool(result.diagnostics["twin_like"]),
            }
        )
    return rows


def build_report() -> dict:
    train = generate(TRAIN_SEED, TRAIN_HOUSEHOLDS, tenant="synthetic-eval")
    held = generate(EVAL_SEED, EVAL_HOUSEHOLDS, tenant="synthetic-eval")
    people, labels, cases = generate_adversarial()
    split = disjoint_splits(
        (train.people, train.labels),
        (held.people, held.labels),
        (people, labels),
    )
    if not split["disjoint"]:
        raise RuntimeError("Synthetic splits overlap; refusing to publish a baseline")
    held_out = run(
        train_seed=TRAIN_SEED,
        eval_seed=EVAL_SEED,
        households=EVAL_HOUSEHOLDS,
        train_households=TRAIN_HOUSEHOLDS,
        link_threshold=9.0,
        review_threshold=0.0,
    )
    counts = held_out["evaluation"]["counts"]
    retrieval = retrieval_summary(held.people, held.labels)
    rows = _case_rows(people, labels, cases)
    if any(row["executed_link"] or row["automatic_linking_enabled"] for row in rows):
        raise RuntimeError("Adversarial baseline executed a link")
    cap_rows = [row for row in rows if row["case"] == "blocking_cap_true_pair"]
    return {
        "adversarial_cases": rows,
        "adversarial_candidate_retrieval": retrieval_summary(people, labels),
        "adversarial_provenance": {
            "seed": ADVERSARIAL_SEED,
            "source": ADVERSARIAL_SOURCE,
            "tenant": ADVERSARIAL_TENANT,
            "truth": "manufactured labels in this fixture; not legacy archive labels",
        },
        "adversarial_scoring_parameters": (
            "initialize_parameters provisional m/u and prior(1, 10000); "
            "not a refit and not a clinical calibration"
        ),
        "advisory": {
            "ai_advisory_enabled": False,
            "executed_links": 0,
            "live_model_connected": False,
            "responses_are": "SIMULATED",
            "semantic_truth_proven_by_schema": False,
            "simulated_validator_status": simulated_contract_matrix(),
            "validator_success_is_not_model_effectiveness": True,
        },
        "all_pair_scoring": {
            "false_splits": counts["false_splits"],
            "is_operational_candidate_recall": False,
            "labeled_pairs_scored": counts["evaluated_labeled_pairs_including_non_blocked"],
            "note": "Every labeled held-out pair is scored even when blocking did not propose it.",
            "true_link_or_review": counts["true_link_and_review_candidates"],
        },
        "automatic_linking_enabled": False,
        "blocking_cap_true_pair_absent_from_candidate_generator": bool(
            cap_rows and not cap_rows[0]["in_candidate_generator"]
        ),
        "candidate_retrieval": {
            **retrieval,
            "note": (
                "Operational candidate recall is only labeled true pairs present in "
                "candidate-generator output. Skipped blocks are listed separately."
            ),
        },
        "executed_links": 0,
        "held_out_skipped_blocks": held_out["evaluation"]["blocking_failures"],
        "legacy_fixtures_excluded_from_fitting_and_truth": list(LEGACY_FIXTURES),
        "legacy_reason": "Archive labels are unverified and are not generated ground truth.",
        "limitations": [
            "Author-written counts are regression evidence, not independent assurance or clinical accuracy.",
            "Name and household-address positive weights use an experimental max-component dependence bound, not a calibrated joint model.",
            "Python keeps identifier plaintext on NormalizedPerson until the object is discarded. Serialized payloads and advisory packets do not.",
            "Oversized blocks that cannot be partitioned under the cap stay pending review. That remainder is not candidate recall.",
            "Migration 0003 does not rewrite pre-existing plaintext rows. Those backups remain sensitive.",
            "Held-out thresholds and m/u values are uncalibrated. This file does not select an operating point.",
            "A skipped block means uncapped candidate recall is not claimed, even when labeled true pairs were retrieved by another pass.",
            "The existing street key drops the house number, so different numbers on the same street can share an address comparison. That is a review signal here, not a link.",
            "Simulated advisory statuses measure the offline validator only. They are not model performance.",
        ],
        "review_denominator": {
            "false_review_candidates": counts["false_review_candidates"],
            "labeled_pairs_scored": counts["evaluated_labeled_pairs_including_non_blocked"],
            "link_candidates_not_executed": counts["link_candidates_not_linked"],
            "note": "Review and link labels are not executed links.",
            "review_candidates": counts["review_candidates"],
        },
        "splits": {
            "disjoint": split["disjoint"],
            "evaluation_households": EVAL_HOUSEHOLDS,
            "evaluation_seed": EVAL_SEED,
            "household_prefix_overlap": split["household_prefix_overlap"],
            "person_id_overlap": split["person_id_overlap"],
            "train_households": TRAIN_HOUSEHOLDS,
            "train_seed": TRAIN_SEED,
        },
    }


def write_report(path: Path) -> dict:
    report = build_report()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report
