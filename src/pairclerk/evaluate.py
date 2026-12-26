"""Seed-separated calibration and explicit held-out record-linkage evaluation."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from .blocking import generate_candidates
from .calibration import calibrate
from .compare import compare, compare_pair, link_eligible, prior
from .config import ALGORITHM_VERSION, DEFAULT_CONFIG
from .normalize import normalize
from .synthetic import generate, generate_name_patterns


def _counts(results, labels, positive_pairs):
    tp = fp = fn = 0
    link_candidates = fp_link_candidates = review_candidates = fp_review = 0
    for result in results:
        pair = tuple(sorted((result.left, result.right)))
        label = labels[pair]
        positive = result.decision != "non_match"
        if result.decision == "link_candidate":
            link_candidates += 1
            fp_link_candidates += not label
        elif result.decision == "review":
            review_candidates += 1
            fp_review += not label
        if label:
            tp += positive
            fn += not positive
        else:
            fp += positive
    # Inactive storage or confirmation flags do not create merges; only review_merge does.
    return {
        "gold_true_pairs": positive_pairs,
        "gold_false_pairs": len(labels) - positive_pairs,
        "true_link_and_review_candidates": tp,
        "false_link_and_review_candidates": fp,
        "false_merges_executed": 0,
        "false_splits": fn,
        "false_link_candidates_if_enabled": fp_link_candidates,
        "false_review_candidates": fp_review,
        "link_candidates_not_linked": link_candidates,
        "review_candidates": review_candidates,
        "automatic_merge_links": 0,
        "automatic_merges_executed": 0,
    }, {
        "blocking_precision": (tp + fp) / len(results) if results else None,
        "blocking_recall": None,
        "precision_link_and_review": tp / (tp + fp) if tp + fp else None,
        "recall_link_and_review": tp / positive_pairs if positive_pairs else None,
        "false_merge_rate_executed": 0.0,
        "false_split_rate": fn / positive_pairs if positive_pairs else None,
        "review_rate_per_record": (link_candidates + review_candidates),
    }


def evaluate_model(dataset, config, score_all_labels: bool = True) -> dict[str, Any]:
    labels = dataset.labels
    normalized = [normalize(person) for person in dataset.people]
    candidates, failures = generate_candidates(normalized, config.candidate_cap_per_record)
    true_pairs = {pair for pair, positive in labels.items() if positive}
    by_id = {person.record.record_id: person for person in normalized}
    candidate_pairs_in_label_set = {pair for pair in candidates if pair in labels}
    # This small gold benchmark scores labeled non-blocked pairs too, exposing blocking misses.
    # Large candidate sets are always capped/skipped with failures retained for real evaluation.
    pairs = set(labels) if score_all_labels else candidate_pairs_in_label_set
    odds = prior(len(true_pairs), len(labels) - len(true_pairs))
    results = []
    for pair in sorted(pairs):
        candidate = candidates.get(pair)
        if candidate is None:
            from .models import Candidate

            candidate = Candidate(*pair, labels=set())
        if score_all_labels or candidate.labels:
            results.append(compare_pair(candidate, by_id, config, odds))
    counts, metrics = _counts(results, labels, len(true_pairs))
    blocked_positives = true_pairs & set(candidates)
    metrics["blocking_recall"] = len(blocked_positives) / len(true_pairs) if true_pairs else None
    metrics["review_rate_per_record"] /= len(dataset.people)
    counts.update(
        {
            "records": len(dataset.people),
            "candidate_pairs_total": len(candidates),
            "labeled_candidate_pairs": len(candidate_pairs_in_label_set),
            "evaluated_labeled_pairs_including_non_blocked": len(results),
            "blocking_failures": len(failures),
        }
    )
    metrics["blocking_recall_by_pass"] = {
        label: len(true_pairs & {pair for pair, c in candidates.items() if label in c.labels})
        / len(true_pairs)
        for label in (
            "pass1_protected_id",
            "pass2_family_key_birth",
            "pass3_address",
            "pass4_unit_address_city",
            "pass5_name_token_hypothesis",
        )
    }
    by_pair = {tuple(sorted((r.left, r.right))): r for r in results}
    subgroup = {"twin_distinct": [0, 0], "other_household_distinct": [0, 0]}
    people_by_id = {person.record_id: person for person in dataset.people}
    for pair, label in labels.items():
        if label:
            continue
        scenarios = {people_by_id[record].scenario for record in pair}
        group = "twin_distinct" if "twin" in scenarios else "other_household_distinct"
        subgroup[group][0] += 1
        subgroup[group][1] += by_pair[pair].decision != "non_match"
    subgroup = {
        group: {"false_distinct_pairs": values[0], "false_link_review_candidates": values[1]}
        for group, values in subgroup.items()
    }
    sweep = []
    for threshold in range(-5, 16):
        chosen = {
            tuple(sorted((r.left, r.right)))
            for r in results
            if r.raw_score >= threshold and link_eligible(r.contributions)
        }
        tp = len(chosen & true_pairs)
        sweep.append(
            {
                "link_candidate_link_threshold": threshold,
                "review_threshold": 0.0,
                "hypothetical_precision_link_and_review": tp / len(chosen) if chosen else None,
                "hypothetical_recall_link_and_review": tp / len(true_pairs) if true_pairs else None,
                "false_link_and_review_candidates": len(chosen) - tp,
                "note": "Not enabled automatic linking; this sweep explores review/link candidate thresholds only.",
            }
        )
    return {
        "counts": counts,
        "metrics": metrics,
        "subgroup": subgroup,
        "threshold_sweep_on_same_held_out_set": sweep,
        "blocking_failures": failures,
    }


def run(
    *,
    train_seed: int,
    eval_seed: int,
    households: int,
    train_households: int,
    link_threshold: float,
    review_threshold: float,
) -> dict[str, Any]:
    train, test = generate(train_seed, train_households), generate(eval_seed, households)
    train_people = {p.record_id: normalize(p) for p in train.people}
    # Use all generated true/false labels from a different seed; no fitting on evaluation rows.
    examples = [
        (compare(train_people[a], train_people[b]), label)
        for (a, b), label in sorted(train.labels.items())
    ]
    config, em = calibrate(examples, DEFAULT_CONFIG)
    config = replace(
        config,
        link_threshold=link_threshold,
        review_threshold=review_threshold,
        automatic_linking=False,
    )
    return {
        "synthetic_only": True,
        "automatic_linking_enabled": False,
        "automatic_merges_executed": 0,
        "algorithm_version": ALGORITHM_VERSION,
        "train_seed": train_seed,
        "evaluation_seed": eval_seed,
        "train_households": train_households,
        "evaluation_households": households,
        "link_threshold_raw_log_odds": link_threshold,
        "review_threshold_raw_log_odds": review_threshold,
        "em": em,
        "evaluation": evaluate_model(test, config),
        "name_shape_stratification_seed_123": name_pattern_metrics(
            generate_name_patterns(seed=123)
        ),
        "limitations": [
            "Manufactured records with designed cases; not clinical validation or a representative prevalence estimate.",
            "All evaluation inputs are generated synthetic records; no legacy fixtures are included.",
            "Twin false-candidate burden requires substantially more labels and stronger controls before any automatic linking.",
            "Address blocks include the house number. Oversized blocks are partitioned by birth month and given name; subsets that remain over the cap are pending review and are not counted as retrieved.",
            "Weak evidence eligibility is an experimental safeguard, not a calibrated guarantee for unknown populations; no weak-only result can be a link candidate.",
            "Manual review remains necessary; raw scores are not calibrated clinical probabilities.",
            "This is an independent Fellegi-Sunter-style engine, not a reconstruction of Matchware.",
        ],
    }


def write_baseline(output: Path = Path("docs/evaluation.json")) -> dict[str, Any]:
    result = run(
        train_seed=71234,
        eval_seed=842021,
        households=120,
        train_households=240,
        link_threshold=9.0,
        review_threshold=0.0,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    e = result["evaluation"]
    c, m = e["counts"], e["metrics"]

    def r(value):
        return "n/a" if value is None else f"{value:.4%}"

    report = [
        "# Baseline synthetic evaluation",
        "",
        "All metric records are manufactured and seeded. All evaluation inputs are synthetically generated; no legacy fixtures are included.",
        "",
        f"Train seed `{result['train_seed']}` (240 households); held-out evaluation seed `{result['evaluation_seed']}` (120 households).",
        f"Link-candidate threshold: `{result['link_threshold_raw_log_odds']}`; review threshold: `{result['review_threshold_raw_log_odds']}`.",
        "Automatic linking and executed automatic merges are **off / zero**.",
        "",
        "| Metric | Result |",
        "|---|---:|",
        f"| Blocking recall on 140 labeled true pairs | {r(m['blocking_recall'])} |",
        f"| Precision at link-or-review operating point | {r(m['precision_link_and_review'])} |",
        f"| Recall at link-or-review operating point | {r(m['recall_link_and_review'])} |",
        f"| False link-and-review candidates (negative gold pairs) | {c['false_link_and_review_candidates']} / {c['gold_false_pairs']} |",
        f"| False splits (true pairs scored non-match) | {c['false_splits']} / {c['gold_true_pairs']} ({r(m['false_split_rate'])}) |",
        f"| False merge operations | {c['false_merges_executed']} |",
        f"| False hypothetical link candidates if future linking were enabled | {c['false_link_candidates_if_enabled']} / {c['gold_false_pairs']} |",
        f"| Link candidates at current threshold, never executed | {c['link_candidates_not_linked']} |",
        f"| Blocking failures, uncapped coverage not claimed | {c['blocking_failures']} |",
        "",
        f"Subgroup details (negative control pairs): `{e['subgroup']}`. These false candidates are **not executed merges**.",
        "",
        "The small labeled benchmark scores every labeled pair for metric coverage while counting blocking misses.",
        "It is a separate scenario from cap-sensitive real-data candidate generation; large block failures are retained.",
        f"The observed large-block failures are `{e['blocking_failures']}`. No candidate was silently truncated; uncapped recall was not proven for any skipped block.",
        "Raw score is the prior term plus log(m/u) contributions after an experimental dependence bound: correlated name components do not all add, and correlated address components do not all add. It is not a calibrated probability.",
        "The thresholds are a conservative starting experiment, not a validated probability or Matchware equivalence.",
        "",
        f"Household per-pass blocking recall is `{m['blocking_recall_by_pass']}`.",
        f"Name-shape micro-strata counts are `{result['name_shape_stratification_seed_123']['strata']}`; generated negative candidates are review/blocking candidates, not false links.",
        "See `docs/evaluation.json` for pair counts, per-pass recall, explicit subgroup details, eligibility-aware threshold exploration, name strata, and the generator/calibration limitations.",
        "",
    ]
    output.with_name("EVALUATION.md").write_text("\n".join(report))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="docs/evaluation.json", type=Path)
    args = parser.parse_args()
    print(json.dumps(write_baseline(args.output), indent=2, sort_keys=True))


def representative_non_match_frame(
    people: list, cap_per_person: int = 40, seed: int = 81202
) -> list[tuple[str, str]]:
    """Deterministic stratified uniform negatives across household/mutation groups.

    Random pair sampling is across the entire frame, while each person has the same initial chance
    to offset family/cohort size. Not a candidate blocker. This constructs u-estimation controls.
    """
    import random
    from collections import defaultdict

    rng = random.Random(seed)
    ordered = sorted(people, key=lambda p: (p.tenant, p.record_id))
    strata = defaultdict(list)
    for i, p in enumerate(ordered):
        for q in ordered[i + 1 :]:
            if p.tenant != q.tenant or p.record_id == q.record_id:
                continue
            strata[p.record_id].append(tuple(sorted((p.record_id, q.record_id))))
    result = []
    for _, pairs in sorted(strata.items()):
        rng.shuffle(pairs)
        result += pairs[:cap_per_person]
    return sorted(set(result))


def name_pattern_metrics(dataset, config=None):
    """False-link-first micro stratification; these are manufactured shape tests."""

    groups = {}
    for pair, label in dataset.labels.items():
        people = {p.record_id: p for p in dataset.people}
        scenario = people[pair[0]].scenario
        groups.setdefault(
            scenario, {"truth": 0, "candidate": 0, "false_candidates": 0, "missing": 0}
        )
        groups[scenario]["truth"] += int(label)
    normalized = [normalize(p) for p in dataset.people]
    candidates, failures = generate_candidates(normalized)
    for pair, label in dataset.labels.items():
        if pair in candidates:
            people = {p.record_id: p for p in dataset.people}
            scenario = people[pair[0]].scenario
            groups[scenario]["candidate"] += 1
            if not label:
                groups[scenario]["false_candidates"] += 1
        else:
            people = {p.record_id: p for p in dataset.people}
            scenario = people[pair[0]].scenario
            if label:
                groups[scenario]["missing"] += 1
    return {
        "records": len(dataset.people),
        "candidate_pairs": len(candidates),
        "strata": groups,
        "false_merges_executed": 0,
        "blocking_failures": failures,
        "truth": "generated, known synthetic labels only",
    }


if __name__ == "__main__":
    main()
