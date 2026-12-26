// Copyright 2026 Roy Woods
use crate::models::{pair_key, Candidate, NormalizedPerson};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};

pub fn blocking_keys(person: &NormalizedPerson) -> Vec<(String, String)> {
    let mut keys = Vec::new();
    if let Some((tenant, kind, value)) = &person.identifier {
        keys.push((
            "pass1_protected_id".into(),
            format!("{tenant}|{kind}|{value}"),
        ));
    }
    if !person.family_name.is_empty() {
        if let Some(birth) = person.record.date_of_birth {
            keys.push((
                "pass2_family_key_birth".into(),
                format!(
                    "{}|{}|{}|{}",
                    person.record.tenant,
                    person.nysiis_name,
                    birth.format("%Y"),
                    birth.format("%-m")
                ),
            ));
            // Python uses birth.month without zero pad: f"{...}|{year}|{month}"
            // Wait: f"{person.record.date_of_birth.year}|{person.record.date_of_birth.month}"
            // month is unpadded integer. I used %-m which is unpadded. Good.
            // But I used birth.format("%Y") which is fine, and %-m.
            if (1..=12).contains(&birth.format("%d").to_string().parse::<u32>().unwrap_or(0)) {
                let day = chrono::Datelike::day(&birth);
                if (1..=12).contains(&day) {
                    let month = chrono::Datelike::month(&birth);
                    let (low, high) = if month <= day {
                        (month, day)
                    } else {
                        (day, month)
                    };
                    keys.push((
                        "pass2_family_key_birth".into(),
                        format!(
                            "{}|{}|ambiguous|{}|{:02}|{:02}",
                            person.record.tenant,
                            person.nysiis_name,
                            chrono::Datelike::year(&birth),
                            low,
                            high
                        ),
                    ));
                }
            }
        }
    }
    let house = if person.house_number.is_empty() {
        "no-house"
    } else {
        person.house_number.as_str()
    };
    if !person.street_key.is_empty() && !person.postal_code.is_empty() {
        keys.push((
            "pass3_address".into(),
            format!(
                "{}|{}|{}|{}",
                person.record.tenant, house, person.street_key, person.postal_code
            ),
        ));
    }
    if !person.street_key.is_empty() && !person.city.is_empty() {
        keys.push((
            "pass4_unit_address_city".into(),
            format!(
                "{}|{}|{}|{}|{}",
                person.record.tenant, house, person.unit, person.street_key, person.city
            ),
        ));
    }
    keys
}

fn emit_pairs(
    label: &str,
    grouped: &[NormalizedPerson],
    pair_labels: &mut BTreeMap<(String, String), BTreeSet<String>>,
    refined: bool,
) -> usize {
    let mut emitted = 0;
    for i in 0..grouped.len() {
        for j in (i + 1)..grouped.len() {
            let left = &grouped[i];
            let right = &grouped[j];
            if left.record.tenant != right.record.tenant
                || left.record.record_id == right.record.record_id
            {
                continue;
            }
            let pair = pair_key(&left.record.record_id, &right.record.record_id);
            pair_labels
                .entry(pair.clone())
                .or_default()
                .insert(label.to_string());
            if refined {
                pair_labels
                    .get_mut(&pair)
                    .unwrap()
                    .insert("bounded_refinement".into());
            }
            emitted += 1;
        }
    }
    emitted
}

fn refinement_key(person: &NormalizedPerson) -> (String, String) {
    let birth_key = person
        .record
        .date_of_birth
        .map(|birth| {
            format!(
                "{}-{:02}",
                chrono::Datelike::year(&birth),
                chrono::Datelike::month(&birth)
            )
        })
        .unwrap_or_else(|| "no-birth".into());
    let given = if person.given_name.is_empty() {
        "no-given".into()
    } else {
        person.given_name.clone()
    };
    (birth_key, given)
}

fn consume_block(
    label: &str,
    grouped: &[NormalizedPerson],
    cap: usize,
    failures: &mut Vec<Value>,
    pair_labels: &mut BTreeMap<(String, String), BTreeSet<String>>,
) {
    let limit = 2 * cap;
    if grouped.len() <= limit {
        emit_pairs(label, grouped, pair_labels, false);
        return;
    }
    let mut bins: BTreeMap<(String, String), Vec<NormalizedPerson>> = BTreeMap::new();
    // Preserve insertion order of people within bins; BTreeMap of keys is fine because
    // we only care about pair sets and pending ids (sorted later).
    let mut bin_order: Vec<(String, String)> = Vec::new();
    for person in grouped {
        let key = refinement_key(person);
        if !bins.contains_key(&key) {
            bin_order.push(key.clone());
        }
        bins.entry(key).or_default().push(person.clone());
    }
    let mut emitted_pairs = 0;
    let mut emitted_people = 0;
    let mut singleton_people = 0;
    let mut pending_ids = Vec::new();
    for key in bin_order {
        let subset = bins.get(&key).unwrap();
        if subset.len() > limit {
            pending_ids.extend(subset.iter().map(|p| p.record.record_id.clone()));
            continue;
        }
        if subset.len() == 1 {
            singleton_people += 1;
            continue;
        }
        emitted_pairs += emit_pairs(label, subset, pair_labels, true);
        emitted_people += subset.len();
    }
    pending_ids.sort();
    failures.push(json!({
        "pass": label,
        "reason": "oversized_block_partitioned",
        "records_in_block": grouped.len(),
        "candidate_cap": cap,
        "pair_limit": limit,
        "pairs_emitted_from_bounded_subsets": emitted_pairs,
        "people_in_emitted_subsets": emitted_people,
        "people_pending_review": pending_ids.len(),
        "pending_review_external_ids": pending_ids,
        "people_not_paired_by_this_block": singleton_people,
        "coverage": if !pending_ids.is_empty() || singleton_people > 0 { "partial" } else { "complete_via_bounded_refinement" },
        "unbounded_pairs_emitted": false,
    }));
}

pub fn generate_candidates(
    people: &[NormalizedPerson],
    cap: usize,
) -> Result<(BTreeMap<(String, String), Candidate>, Vec<Value>), String> {
    let mut counts: HashMap<(String, String), usize> = HashMap::new();
    for person in people {
        *counts
            .entry((
                person.record.tenant.clone(),
                person.record.record_id.clone(),
            ))
            .or_default() += 1;
    }
    if counts.values().any(|c| *c > 1) {
        return Err(
            "Candidate matching requires unique (tenant, external_id) pairs; qualify source IDs before matching."
                .into(),
        );
    }
    let mut blocks: BTreeMap<(String, String), Vec<NormalizedPerson>> = BTreeMap::new();
    for person in people {
        for (label, value) in blocking_keys(person) {
            blocks
                .entry((label, value))
                .or_default()
                .push(person.clone());
        }
    }
    let mut pair_labels: BTreeMap<(String, String), BTreeSet<String>> = BTreeMap::new();
    let mut failures = Vec::new();
    let first_keys: Vec<_> = blocks.keys().cloned().collect();
    for key in first_keys {
        let grouped = blocks.get(&key).unwrap().clone();
        consume_block(&key.0, &grouped, cap, &mut failures, &mut pair_labels);
    }
    for person in people {
        let mut keys: BTreeSet<Vec<String>> = BTreeSet::new();
        for parse in &person.name_keys {
            let mut tokens = parse.given_tokens.clone();
            tokens.extend(parse.family_tokens.clone());
            tokens.sort();
            keys.insert(tokens);
        }
        for key in keys {
            if key.len() < 2 {
                continue;
            }
            blocks
                .entry((
                    "pass5_name_token_hypothesis".into(),
                    format!("{}|{}", person.record.tenant, key.join("|")),
                ))
                .or_default()
                .push(person.clone());
        }
    }
    let pass5: Vec<_> = blocks
        .iter()
        .filter(|(k, grouped)| k.0 == "pass5_name_token_hypothesis" && grouped.len() >= 2)
        .map(|(k, g)| (k.clone(), g.clone()))
        .collect();
    for (key, grouped) in pass5 {
        consume_block(&key.0, &grouped, cap, &mut failures, &mut pair_labels);
    }
    let candidates = pair_labels
        .into_iter()
        .map(|(pair, labels)| {
            (
                pair.clone(),
                Candidate {
                    left: pair.0,
                    right: pair.1,
                    labels,
                },
            )
        })
        .collect();
    Ok((candidates, failures))
}
