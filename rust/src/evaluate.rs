// Copyright 2026 Roy Woods
use crate::blocking::generate_candidates;
use crate::calibration::calibrate;
use crate::compare::{compare, compare_pair, link_eligible, prior};
use crate::config::{default_config, MatchConfig, ALGORITHM_VERSION};
use crate::models::{pair_key, Candidate, MatchResult, SyntheticDataset};
use crate::normalize::normalize;
use crate::synthetic::{generate, generate_name_patterns};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

fn label_map(dataset: &SyntheticDataset) -> BTreeMap<(String, String), bool> {
    dataset.labels.iter().cloned().collect()
}

pub fn evaluate_model(dataset: &SyntheticDataset, config: &MatchConfig) -> Result<Value, String> {
    let labels = label_map(dataset);
    let normalized: Vec<_> = dataset.people.iter().map(normalize).collect();
    let (candidates, failures) = generate_candidates(&normalized, config.candidate_cap_per_record)?;
    let true_pairs: BTreeSet<_> = labels
        .iter()
        .filter(|(_, v)| **v)
        .map(|(k, _)| k.clone())
        .collect();
    let by_id: BTreeMap<_, _> = normalized
        .iter()
        .map(|p| (p.record.record_id.clone(), p.clone()))
        .collect();
    let candidate_pairs_in_label_set: BTreeSet<_> = candidates
        .keys()
        .filter(|pair| labels.contains_key(*pair))
        .cloned()
        .collect();
    let odds = prior(true_pairs.len(), labels.len() - true_pairs.len());
    let mut results = Vec::new();
    for pair in labels.keys() {
        let candidate = candidates.get(pair).cloned().unwrap_or(Candidate {
            left: pair.0.clone(),
            right: pair.1.clone(),
            labels: BTreeSet::new(),
        });
        results.push(compare_pair(&candidate, &by_id, config, odds)?);
    }
    let mut tp = 0;
    let mut fp = 0;
    let mut fn_ = 0;
    let mut link_candidates = 0;
    let mut fp_link = 0;
    let mut review_candidates = 0;
    let mut fp_review = 0;
    for result in &results {
        let pair = pair_key(&result.left, &result.right);
        let label = labels[&pair];
        let positive = result.decision != "non_match";
        if result.decision == "link_candidate" {
            link_candidates += 1;
            if !label {
                fp_link += 1;
            }
        } else if result.decision == "review" {
            review_candidates += 1;
            if !label {
                fp_review += 1;
            }
        }
        if label {
            if positive {
                tp += 1;
            } else {
                fn_ += 1;
            }
        } else if positive {
            fp += 1;
        }
    }
    let blocked_positives = true_pairs
        .intersection(&candidates.keys().cloned().collect())
        .count();
    let mut recall_by_pass = serde_json::Map::new();
    for pass in [
        "pass1_protected_id",
        "pass2_family_key_birth",
        "pass3_address",
        "pass4_unit_address_city",
        "pass5_name_token_hypothesis",
    ] {
        let hit = true_pairs
            .iter()
            .filter(|pair| {
                candidates
                    .get(*pair)
                    .map(|c| c.labels.contains(pass))
                    .unwrap_or(false)
            })
            .count();
        recall_by_pass.insert(pass.into(), json!(hit as f64 / true_pairs.len() as f64));
    }
    let by_pair: BTreeMap<_, _> = results
        .iter()
        .map(|r| (pair_key(&r.left, &r.right), r))
        .collect();
    let people_by_id: BTreeMap<_, _> = dataset
        .people
        .iter()
        .map(|p| (p.record_id.clone(), p))
        .collect();
    let mut twin = [0, 0];
    let mut household = [0, 0];
    for (pair, label) in &labels {
        if *label {
            continue;
        }
        let scenarios = [
            people_by_id[&pair.0].scenario.as_str(),
            people_by_id[&pair.1].scenario.as_str(),
        ];
        let group = if scenarios.contains(&"twin") {
            &mut twin
        } else {
            &mut household
        };
        group[0] += 1;
        if by_pair[pair].decision != "non_match" {
            group[1] += 1;
        }
    }
    let mut sweep = Vec::new();
    for threshold in -5..16 {
        let chosen: BTreeSet<_> = results
            .iter()
            .filter(|r| r.raw_score >= threshold as f64 && link_eligible(&r.contributions))
            .map(|r| pair_key(&r.left, &r.right))
            .collect();
        let tp_s = chosen.intersection(&true_pairs).count();
        sweep.push(json!({
            "link_candidate_link_threshold": threshold,
            "review_threshold": 0.0,
            "hypothetical_precision_link_and_review": if chosen.is_empty() { Value::Null } else { json!(tp_s as f64 / chosen.len() as f64) },
            "hypothetical_recall_link_and_review": if true_pairs.is_empty() { Value::Null } else { json!(tp_s as f64 / true_pairs.len() as f64) },
            "false_link_and_review_candidates": chosen.len() - tp_s,
            "note": "Not enabled automatic linking; this sweep explores review/link candidate thresholds only.",
        }));
    }
    Ok(json!({
        "counts": {
            "gold_true_pairs": true_pairs.len(),
            "gold_false_pairs": labels.len() - true_pairs.len(),
            "true_link_and_review_candidates": tp,
            "false_link_and_review_candidates": fp,
            "false_merges_executed": 0,
            "false_splits": fn_,
            "false_link_candidates_if_enabled": fp_link,
            "false_review_candidates": fp_review,
            "link_candidates_not_linked": link_candidates,
            "review_candidates": review_candidates,
            "automatic_merge_links": 0,
            "automatic_merges_executed": 0,
            "records": dataset.people.len(),
            "candidate_pairs_total": candidates.len(),
            "labeled_candidate_pairs": candidate_pairs_in_label_set.len(),
            "evaluated_labeled_pairs_including_non_blocked": results.len(),
            "blocking_failures": failures.len(),
        },
        "metrics": {
            "blocking_precision": if results.is_empty() { Value::Null } else { json!((tp + fp) as f64 / results.len() as f64) },
            "blocking_recall": if true_pairs.is_empty() { Value::Null } else { json!(blocked_positives as f64 / true_pairs.len() as f64) },
            "precision_link_and_review": if tp + fp == 0 { Value::Null } else { json!(tp as f64 / (tp + fp) as f64) },
            "recall_link_and_review": if true_pairs.is_empty() { Value::Null } else { json!(tp as f64 / true_pairs.len() as f64) },
            "false_merge_rate_executed": 0.0,
            "false_split_rate": if true_pairs.is_empty() { Value::Null } else { json!(fn_ as f64 / true_pairs.len() as f64) },
            "review_rate_per_record": (link_candidates + review_candidates) as f64 / dataset.people.len() as f64,
            "blocking_recall_by_pass": recall_by_pass,
        },
        "subgroup": {
            "twin_distinct": {"false_distinct_pairs": twin[0], "false_link_review_candidates": twin[1]},
            "other_household_distinct": {"false_distinct_pairs": household[0], "false_link_review_candidates": household[1]},
        },
        "threshold_sweep_on_same_held_out_set": sweep,
        "blocking_failures": failures,
        "pair_results": results.iter().map(result_brief).collect::<Vec<_>>(),
    }))
}

fn result_brief(result: &MatchResult) -> Value {
    json!({
        "left": result.left,
        "right": result.right,
        "raw_score": result.raw_score,
        "decision": result.decision,
        "blocking_passes": result.blocking_passes,
        "automatic_linking_enabled": false,
    })
}

pub fn name_pattern_metrics(dataset: &SyntheticDataset) -> Result<Value, String> {
    let mut groups: BTreeMap<String, BTreeMap<String, i64>> = BTreeMap::new();
    let people: BTreeMap<_, _> = dataset
        .people
        .iter()
        .map(|p| (p.record_id.clone(), p))
        .collect();
    for (pair, label) in &dataset.labels {
        let scenario = people[&pair.0].scenario.clone();
        let entry = groups.entry(scenario).or_insert_with(|| {
            [
                ("truth".into(), 0),
                ("candidate".into(), 0),
                ("false_candidates".into(), 0),
                ("missing".into(), 0),
            ]
            .into_iter()
            .collect()
        });
        *entry.get_mut("truth").unwrap() += i64::from(*label);
    }
    let normalized: Vec<_> = dataset.people.iter().map(normalize).collect();
    let (candidates, failures) = generate_candidates(&normalized, 25)?;
    for (pair, label) in &dataset.labels {
        let scenario = people[&pair.0].scenario.clone();
        let entry = groups.get_mut(&scenario).unwrap();
        if candidates.contains_key(pair) {
            *entry.get_mut("candidate").unwrap() += 1;
            if !*label {
                *entry.get_mut("false_candidates").unwrap() += 1;
            }
        } else if *label {
            *entry.get_mut("missing").unwrap() += 1;
        }
    }
    Ok(json!({
        "records": dataset.people.len(),
        "candidate_pairs": candidates.len(),
        "strata": groups,
        "false_merges_executed": 0,
        "blocking_failures": failures,
        "truth": "generated, known synthetic labels only",
    }))
}

pub fn run(
    train_seed: u64,
    eval_seed: u64,
    households: usize,
    train_households: usize,
    link_threshold: f64,
    review_threshold: f64,
) -> Result<Value, String> {
    let train = generate(train_seed, train_households, "synthetic-eval");
    let test = generate(eval_seed, households, "synthetic-eval");
    let train_people: BTreeMap<_, _> = train
        .people
        .iter()
        .map(|p| (p.record_id.clone(), normalize(p)))
        .collect();
    let mut examples = Vec::new();
    let mut labels = train.labels.clone();
    labels.sort_by(|a, b| a.0.cmp(&b.0));
    for ((a, b), label) in labels {
        examples.push((
            compare(&train_people[&a], &train_people[&b], &default_config())?,
            label,
        ));
    }
    let (mut config, em) = calibrate(&examples, &default_config());
    config.link_threshold = link_threshold;
    config.review_threshold = review_threshold;
    config.automatic_linking = false;
    Ok(json!({
        "synthetic_only": true,
        "automatic_linking_enabled": false,
        "automatic_merges_executed": 0,
        "algorithm_version": ALGORITHM_VERSION,
        "train_seed": train_seed,
        "evaluation_seed": eval_seed,
        "train_households": train_households,
        "evaluation_households": households,
        "link_threshold_raw_log_odds": link_threshold,
        "review_threshold_raw_log_odds": review_threshold,
        "em": em,
        "evaluation": evaluate_model(&test, &config)?,
        "name_shape_stratification_seed_123": name_pattern_metrics(&generate_name_patterns(123, 12))?,
        "limitations": [
            "Manufactured records with designed cases; not clinical validation or a representative prevalence estimate.",
            "All evaluation inputs are generated synthetic records; no legacy fixtures are included.",
            "Twin false-candidate burden requires substantially more labels and stronger controls before any automatic linking.",
            "Address blocks include the house number. Oversized blocks are partitioned by birth month and given name; subsets that remain over the cap are pending review and are not counted as retrieved.",
            "Weak evidence eligibility is an experimental safeguard, not a calibrated guarantee for unknown populations; no weak-only result can be a link candidate.",
            "Manual review remains necessary; raw scores are not calibrated clinical probabilities.",
            "This is an independent Fellegi-Sunter-style engine, not a reconstruction of Matchware.",
        ],
    }))
}

pub fn write_baseline(output: &Path) -> Result<Value, String> {
    let result = run(71234, 842021, 120, 240, 9.0, 0.0)?;
    if let Some(parent) = output.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    std::fs::write(
        output,
        serde_json::to_string_pretty(&result).unwrap() + "\n",
    )
    .map_err(|e| e.to_string())?;
    Ok(result)
}
