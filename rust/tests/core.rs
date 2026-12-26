// Copyright 2026 Roy Woods
use chrono::NaiveDate;
use pairclerk::blocking::{blocking_keys, generate_candidates};
use pairclerk::calibration::calibrate;
use pairclerk::compare::{compare, compare_pair, edit_distance, initialize_parameters, prior};
use pairclerk::config::{default_config, ALGORITHM_VERSION};
use pairclerk::evaluate::run;
use pairclerk::models::{Candidate, Person};
use pairclerk::normalize::{address_parts, normalize, nysiis};
use pairclerk::synthetic::generate;
use pairclerk::workflow::evaluate_candidates;
use std::collections::BTreeSet;

fn person(first: &str, last: &str, record_id: &str) -> Person {
    Person::new(record_id, first, last)
}

#[test]
fn edit_distance_handles_transpose_deletion_insert() {
    assert_eq!(edit_distance("SMART", "SMRAT"), 2);
    assert_eq!(edit_distance("SMITH", "SMIT"), 1);
    assert_eq!(edit_distance("", "ABC"), 3);
}

#[test]
fn nicknames_are_not_inferred_and_phonetics_are_optional() {
    let robert = compare(
        &normalize(&person("Robert", "Smith", "a")),
        &normalize(&person("Bob", "Smith", "b")),
        &default_config(),
    )
    .unwrap();
    assert!(robert
        .iter()
        .any(|c| c.comparison == "disagreement:different"));
    let typo = compare(
        &normalize(&person("William", "Smith", "a")),
        &normalize(&person("William", "Smit", "b")),
        &default_config(),
    )
    .unwrap();
    assert!(typo.iter().any(|c| c.comparison == "partial:distance_1"));
    assert!(!nysiis("Smith").is_empty());
    let mut a = person("Alan", "Knight", "a");
    let mut b = person("Alan", "Naght", "b");
    a.family_name = "Knight".into();
    b.family_name = "Naght".into();
    assert_eq!(nysiis("KNIGHT"), nysiis("NAGHT"));
    let on = compare(&normalize(&a), &normalize(&b), &default_config()).unwrap();
    assert!(on.iter().any(|c| c.comparison == "partial:phonetic"));
    let mut off_cfg = default_config();
    off_cfg.use_nysiis = false;
    let off = compare(&normalize(&a), &normalize(&b), &off_cfg).unwrap();
    assert!(!off.iter().any(|c| c.comparison == "partial:phonetic"));
}

#[test]
fn exact_transposed_and_near_dates() {
    let mut a = person("William", "Smith", "a");
    a.date_of_birth = NaiveDate::from_ymd_opt(1980, 12, 6);
    let mut same = a.clone();
    same.record_id = "b".into();
    let mut transposed = a.clone();
    transposed.record_id = "b".into();
    transposed.date_of_birth = NaiveDate::from_ymd_opt(1980, 6, 12);
    let mut near = a.clone();
    near.record_id = "b".into();
    near.date_of_birth = NaiveDate::from_ymd_opt(1980, 12, 5);
    let same_c = compare(&normalize(&a), &normalize(&same), &default_config()).unwrap();
    let trans_c = compare(&normalize(&a), &normalize(&transposed), &default_config()).unwrap();
    let near_c = compare(&normalize(&a), &normalize(&near), &default_config()).unwrap();
    assert!(same_c.iter().any(|c| c.comparison == "agreement:exact"));
    assert!(trans_c
        .iter()
        .any(|c| c.comparison == "partial:transposition"));
    assert!(near_c.iter().any(|c| c.comparison == "partial:distance_1"));
}

#[test]
fn missing_fields_have_no_fabricated_weight() {
    let mut a = person("William", "Smith", "a");
    a.address.clear();
    let mut b = a.clone();
    b.record_id = "b".into();
    let result = compare(&normalize(&a), &normalize(&b), &default_config()).unwrap();
    assert!(result
        .iter()
        .filter(|c| c.missing)
        .all(|c| c.contribution.is_none()));
    assert!(result.iter().any(|c| c.missing));
}

#[test]
fn identifier_is_tenant_and_type_scoped() {
    let mut a = person("William", "Smith", "a");
    a.identifier = Some("001-A".into());
    a.identifier_type = Some("EMPLOYER-A".into());
    let mut b = a.clone();
    b.record_id = "b".into();
    b.identifier_type = Some("EMPLOYER-B".into());
    let na = normalize(&a);
    let nb = normalize(&b);
    assert_ne!(na.identifier, nb.identifier);
    assert_eq!(nb.identifier.unwrap().2, "001-a");
}

#[test]
fn nysiis_birth_block_catches_day_month_swap() {
    let mut a = person("William", "Smith", "a");
    a.date_of_birth = NaiveDate::from_ymd_opt(1980, 12, 6);
    let mut b = a.clone();
    b.record_id = "b".into();
    b.date_of_birth = NaiveDate::from_ymd_opt(1980, 6, 12);
    let ka: BTreeSet<_> = blocking_keys(&normalize(&a)).into_iter().collect();
    let kb: BTreeSet<_> = blocking_keys(&normalize(&b)).into_iter().collect();
    assert!(!ka.is_disjoint(&kb));
}

#[test]
fn address_normalizes_road_direction_and_keeps_unit_separate() {
    assert_eq!(
        address_parts("123 North Road APT 8"),
        ("123".into(), "N RD".into(), "8".into())
    );
}

#[test]
fn no_cross_tenant_candidates() {
    let mut a = person("William", "Smith", "a");
    a.date_of_birth = NaiveDate::from_ymd_opt(1980, 12, 6);
    let mut b = a.clone();
    b.record_id = "b".into();
    b.date_of_birth = NaiveDate::from_ymd_opt(1980, 6, 12);
    let mut c = a.clone();
    c.record_id = "c".into();
    c.tenant = "elsewhere".into();
    let (candidates, failures) =
        generate_candidates(&[normalize(&a), normalize(&b), normalize(&c)], 25).unwrap();
    assert_eq!(candidates.len(), 1);
    assert!(candidates.contains_key(&("a".into(), "b".into())));
    assert!(failures.is_empty());
}

#[test]
fn large_blocks_are_explicit() {
    let records: Vec<_> = (0..60)
        .map(|i| {
            let mut p = person("A", "SMITH", &format!("p{i}"));
            p.address = "RD".into();
            p.postal_code = "1".into();
            normalize(&p)
        })
        .collect();
    let (_, failures) = generate_candidates(&records, 10).unwrap();
    let passes: BTreeSet<_> = failures
        .iter()
        .map(|f| f["pass"].as_str().unwrap().to_string())
        .collect();
    assert!(passes.contains("pass3_address"));
    assert!(passes.contains("pass5_name_token_hypothesis"));
    assert!(failures
        .iter()
        .all(|f| f["reason"] == "oversized_block_partitioned"));
    assert!(failures
        .iter()
        .all(|f| f["unbounded_pairs_emitted"] == false));
    assert!(failures.iter().all(|f| f["people_pending_review"] == 60));
}

#[test]
fn seed_generation_is_deterministic() {
    let a = generate(3123, 20, "experiment");
    let b = generate(3123, 20, "experiment");
    assert_eq!(a.people, b.people);
    assert_eq!(a.labels, b.labels);
    assert_eq!(
        a.people
            .iter()
            .map(|p| &p.record_id)
            .collect::<BTreeSet<_>>()
            .len(),
        a.people.len()
    );
}

#[test]
fn automatic_linking_is_off_and_uncalibrated_scoring_fails() {
    assert!(!default_config().automatic_linking);
    let a = normalize(&person("William", "Smith", "a"));
    let b = normalize(&person("William", "Smith", "b"));
    let mut by_id = std::collections::BTreeMap::new();
    by_id.insert("a".into(), a);
    by_id.insert("b".into(), b);
    let err = compare_pair(
        &Candidate {
            left: "a".into(),
            right: "b".into(),
            labels: BTreeSet::new(),
        },
        &by_id,
        &default_config(),
        0.0,
    )
    .unwrap_err();
    assert!(err.contains("Calibrate"));
}

#[test]
fn workflow_never_executes_automatic_merges() {
    let mut a = person("William", "Smith", "a");
    a.address = "123 Road".into();
    a.postal_code = "10000".into();
    a.date_of_birth = NaiveDate::from_ymd_opt(1935, 1, 1);
    let mut b = a.clone();
    b.record_id = "b".into();
    let people = vec![normalize(&a), normalize(&b)];
    let config = initialize_parameters(&default_config());
    let (results, _, merges) = evaluate_candidates(&people, &config, 1, 1).unwrap();
    assert!(merges.is_empty());
    assert!(results.iter().all(|r| !r.automatic_linking_enabled));
    assert!(results.iter().all(|r| r.route == "no_automatic_execution"));
}

#[test]
fn held_out_evaluation_reproduces_python_counts() {
    let result = run(71234, 842021, 120, 240, 9.0, 0.0).unwrap();
    let counts = &result["evaluation"]["counts"];
    assert_eq!(result["automatic_linking_enabled"], false);
    assert_eq!(counts["gold_true_pairs"], 140);
    assert_eq!(counts["gold_false_pairs"], 634);
    assert_eq!(counts["false_splits"], 0);
    assert_eq!(counts["false_review_candidates"], 38);
    assert_eq!(counts["false_link_candidates_if_enabled"], 0);
    assert_eq!(counts["automatic_merges_executed"], 0);
    assert_eq!(result["evaluation"]["metrics"]["blocking_recall"], 1.0);
    assert_eq!(result["algorithm_version"], ALGORITHM_VERSION);
}

#[test]
fn calibration_probabilities_sum_to_one() {
    let d = generate(20, 30, "experiment");
    let by: std::collections::BTreeMap<_, _> = d
        .people
        .iter()
        .map(|p| (p.record_id.clone(), normalize(p)))
        .collect();
    let examples: Vec<_> = d
        .labels
        .iter()
        .map(|((a, b), label)| (compare(&by[a], &by[b], &default_config()).unwrap(), *label))
        .collect();
    let (config, stats) = calibrate(&examples, &default_config());
    for field in config.m_probabilities.keys() {
        let m: f64 = config.m_probabilities[field].values().sum();
        let u: f64 = config.u_probabilities[field].values().sum();
        assert!((m - 1.0).abs() < 1e-9);
        assert!((u - 1.0).abs() < 1e-9);
    }
    assert_eq!(stats["labeled"], d.labels.len());
}

#[test]
fn duplicate_external_ids_fail() {
    let mut a = person("William", "Smith", "same");
    a.source = "alpha".into();
    let mut b = person("William", "Smith", "same");
    b.source = "beta".into();
    let err = generate_candidates(&[normalize(&a), normalize(&b)], 25).unwrap_err();
    assert!(err.contains("unique"));
}

#[test]
fn sex_only_agreement_never_links() {
    let mut left = person("William", "Ainsworth", "a");
    left.sex = "F".into();
    let mut right = person("Robert", "Zielinski", "b");
    right.sex = "F".into();
    let config = initialize_parameters(&default_config());
    let mut by_id = std::collections::BTreeMap::new();
    by_id.insert("a".into(), normalize(&left));
    by_id.insert("b".into(), normalize(&right));
    let result = compare_pair(
        &Candidate {
            left: "a".into(),
            right: "b".into(),
            labels: ["pass1_protected_id".into()].into_iter().collect(),
        },
        &by_id,
        &config,
        prior(1, 10_000),
    )
    .unwrap();
    assert!(result.raw_score < default_config().link_threshold);
    assert_eq!(result.decision, "non_match");
}
