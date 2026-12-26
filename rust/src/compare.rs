// Copyright 2026 Roy Woods
use crate::config::{
    default_config, MatchConfig, ALGORITHM_VERSION, FIELDS, SCORING_PARAMETER_VERSION,
};
use crate::evidence_policy::{decide, pair_diagnostics};
use crate::identifier_quality::identifier_contribution;
use crate::models::{scored_level, Candidate, FieldContribution, MatchResult, NormalizedPerson};
use chrono::Datelike;
use std::collections::{BTreeMap, BTreeSet};

pub fn edit_distance(a: &str, b: &str) -> usize {
    let (a, b) = if a.chars().count() < b.chars().count() {
        (b, a)
    } else {
        (a, b)
    };
    let b_chars: Vec<char> = b.chars().collect();
    let mut row: Vec<usize> = (0..=b_chars.len()).collect();
    for (i, ca) in a.chars().enumerate() {
        let mut nxt = vec![i + 1];
        for (j, cb) in b_chars.iter().enumerate() {
            nxt.push(
                (nxt[j] + 1)
                    .min(row[j + 1] + 1)
                    .min(row[j] + usize::from(ca != *cb)),
            );
        }
        row = nxt;
    }
    *row.last().unwrap()
}

pub fn name_hypotheses(
    a: &NormalizedPerson,
    b: &NormalizedPerson,
    config: &MatchConfig,
) -> Vec<FieldContribution> {
    let mut explanations = Vec::new();
    if config.enable_name_order_hypothesis
        && a.given_name == b.family_name
        && a.family_name == b.given_name
    {
        let mut c = FieldContribution::new("name_order", "partial");
        c.hypothesis =
            Some("configured_order_hypothesis; weaker and never sufficient alone".into());
        explanations.push(c);
    }
    for kind in [
        "configured_suffix_hypothesis",
        "configured_transliteration_hypothesis",
    ] {
        let a_has = a
            .name_keys
            .iter()
            .any(|p| p.kind == kind && b.name_keys.contains(p));
        let b_has = b
            .name_keys
            .iter()
            .any(|p| p.kind == kind && a.name_keys.contains(p));
        if a_has || b_has {
            let mut c = FieldContribution::new("name_alternative", "partial");
            c.hypothesis = Some(format!("{kind}; scored separately when configured"));
            explanations.push(c);
        }
    }
    if !explanations.is_empty() {
        return explanations;
    }
    for left in &a.name_keys {
        if left.kind != "declared" && left.kind != "token_boundary_hypothesis" {
            continue;
        }
        for right in &b.name_keys {
            if right.kind != "declared" && right.kind != "token_boundary_hypothesis" {
                continue;
            }
            let left_family: BTreeSet<_> = left.family_tokens.iter().collect();
            let right_family: BTreeSet<_> = right.family_tokens.iter().collect();
            if left_family.is_disjoint(&right_family) {
                continue;
            }
            if right.family_tokens != left.family_tokens {
                let left_given: BTreeSet<_> = left.given_tokens.iter().collect();
                let right_given: BTreeSet<_> = right.given_tokens.iter().collect();
                if !left_given.is_disjoint(&right_family) || !right_given.is_disjoint(&left_family)
                {
                    let mut c = FieldContribution::new("name_order", "partial");
                    c.hypothesis =
                        Some("generic family-token composition; never automatic alone".into());
                    return vec![c];
                }
            }
        }
    }
    let mut c = FieldContribution::new("name_structure", "disagreement");
    c.hypothesis = Some("no recorded alternate name evidence".into());
    vec![c]
}

pub fn address_contribution(a: &NormalizedPerson, b: &NormalizedPerson) -> FieldContribution {
    if a.street_key.is_empty() || b.street_key.is_empty() {
        let mut c = FieldContribution::new("address", "missing");
        c.missing = true;
        c.outcome = Some("missing_street".into());
        return c;
    }
    if a.street_key != b.street_key {
        let mut c = FieldContribution::new("address", "disagreement:different");
        c.outcome = Some("street_disagreement".into());
        return c;
    }
    if !a.house_number.is_empty() && !b.house_number.is_empty() && a.house_number != b.house_number
    {
        let mut c = FieldContribution::new("address", "disagreement:house_conflict");
        c.outcome = Some("house_number_conflict".into());
        c.hypothesis = Some(
            "different house numbers are not full address agreement and are not a move veto".into(),
        );
        return c;
    }
    if !a.unit.is_empty() && !b.unit.is_empty() && a.unit != b.unit {
        let mut c = FieldContribution::new("address", "partial:unit_conflict");
        c.outcome = Some("unit_conflict_not_veto".into());
        c.hypothesis =
            Some("different units are not full address agreement and are not a veto".into());
        return c;
    }
    if a.house_number.is_empty() || b.house_number.is_empty() {
        let mut c = FieldContribution::new("address", "partial:street_only");
        c.outcome = Some("street_only_not_proof".into());
        c.hypothesis = Some("street without a house number is not independent proof".into());
        return c;
    }
    let mut c = FieldContribution::new("address", "agreement:full");
    c.outcome = Some("full_address".into());
    c
}

pub fn compare(
    a: &NormalizedPerson,
    b: &NormalizedPerson,
    config: &MatchConfig,
) -> Result<Vec<FieldContribution>, String> {
    if a.record.tenant != b.record.tenant {
        return Err("Cross-tenant comparison is forbidden".into());
    }
    let mut result = vec![identifier_contribution(a, b)];
    match (a.date_of_birth, b.date_of_birth) {
        (Some(x), Some(y)) => {
            let delta = (x - y).num_days().abs();
            let (s, why) = if delta == 0 {
                ("agreement", "exact")
            } else if delta <= 2 {
                ("partial", "distance_1")
            } else if delta <= 7 {
                ("partial", "distance_3_7")
            } else if x.year() == y.year() && x.day() == y.month() && x.month() == y.day() {
                ("partial", "transposition")
            } else if (x.year(), x.month()) == (y.year(), y.month()) {
                ("disagreement", "day_or_month")
            } else {
                ("disagreement", "different")
            };
            result.push(FieldContribution::new("birth_date", format!("{s}:{why}")));
        }
        _ => {
            let mut c = FieldContribution::new("birth_date", "missing");
            c.missing = true;
            result.push(c);
        }
    }
    for field in [
        "given_name",
        "family_name",
        "address",
        "city",
        "postal_code",
        "sex",
    ] {
        if field == "address" {
            result.push(address_contribution(a, b));
            continue;
        }
        let (left, right) = match field {
            "given_name" => (a.given_name.as_str(), b.given_name.as_str()),
            "family_name" => (a.family_name.as_str(), b.family_name.as_str()),
            "city" => (a.city.as_str(), b.city.as_str()),
            "postal_code" => (a.postal_code.as_str(), b.postal_code.as_str()),
            _ => (a.sex.as_str(), b.sex.as_str()),
        };
        if left.is_empty() || right.is_empty() {
            let mut c = FieldContribution::new(field, "missing");
            c.missing = true;
            result.push(c);
            continue;
        }
        let mut s = if left == right {
            Some("agreement")
        } else {
            None
        };
        let mut why = "exact";
        if s.is_none() {
            let d = edit_distance(left, right);
            if d == 1 && field != "sex" && left.chars().count().max(right.chars().count()) >= 4 {
                s = Some("partial");
                why = "distance_1";
            } else if d == 2 && left.chars().count().min(right.chars().count()) >= 6 {
                s = Some("partial");
                why = "distance_2";
            } else if field == "family_name"
                && config.use_nysiis
                && !a.nysiis_name.is_empty()
                && a.nysiis_name == b.nysiis_name
                && a.given_name == b.given_name
                && a.given_name.is_ascii()
                && a.family_name.is_ascii()
            {
                s = Some("partial");
                why = "phonetic";
            } else {
                s = Some("disagreement");
                why = "different";
            }
        }
        let extras = if field == "family_name" {
            name_hypotheses(a, b, config)
        } else {
            Vec::new()
        };
        if s == Some("disagreement")
            && extras.first().map(|e| e.comparison.as_str()) == Some("partial")
        {
            let mut c = FieldContribution::new(field, "partial");
            c.hypothesis = extras[0].hypothesis.clone();
            result.push(c);
        } else {
            result.push(FieldContribution::new(
                field,
                format!("{}:{why}", s.unwrap()),
            ));
        }
    }
    Ok(result)
}

pub fn prior(p: usize, n: usize) -> f64 {
    (p as f64 + 1.0) / (p as f64 + n as f64 + 2.0)
}

pub fn initialize_parameters(cfg: &MatchConfig) -> MatchConfig {
    let mut m = BTreeMap::new();
    let mut u = BTreeMap::new();
    for field in FIELDS {
        let mut m_levels = BTreeMap::new();
        m_levels.insert("agreement".into(), 0.93);
        m_levels.insert("partial".into(), 0.05);
        m_levels.insert("disagreement".into(), 0.02);
        let mut u_levels = BTreeMap::new();
        u_levels.insert(
            "agreement".into(),
            if field == "identifier" { 0.005 } else { 0.08 },
        );
        u_levels.insert("partial".into(), 0.04);
        u_levels.insert(
            "disagreement".into(),
            if field == "identifier" { 0.955 } else { 0.88 },
        );
        m.insert(field.to_string(), m_levels);
        u.insert(field.to_string(), u_levels);
    }
    let mut out = cfg.clone();
    out.m_probabilities = m;
    out.u_probabilities = u;
    out.parameter_version = SCORING_PARAMETER_VERSION.into();
    out
}

fn collapse_dependent_group(contributions: &mut [FieldContribution], fields: &[&str]) {
    let members: Vec<usize> = contributions
        .iter()
        .enumerate()
        .filter(|(_, item)| fields.contains(&item.field.as_str()) && item.contribution.is_some())
        .map(|(i, _)| i)
        .collect();
    for (sign, positive) in [(1.0, true), (-1.0, false)] {
        let subset: Vec<usize> = members
            .iter()
            .copied()
            .filter(|&i| contributions[i].contribution.unwrap() * sign > 0.0)
            .collect();
        if subset.len() < 2 {
            continue;
        }
        let keeper = if positive {
            *subset
                .iter()
                .max_by(|&&a, &&b| {
                    contributions[a]
                        .contribution
                        .partial_cmp(&contributions[b].contribution)
                        .unwrap()
                })
                .unwrap()
        } else {
            *subset
                .iter()
                .min_by(|&&a, &&b| {
                    contributions[a]
                        .contribution
                        .partial_cmp(&contributions[b].contribution)
                        .unwrap()
                })
                .unwrap()
        };
        let note = if positive {
            "correlated_positive_not_added"
        } else {
            "correlated_negative_not_stacked"
        };
        for i in subset {
            if contributions[i].marginal_contribution.is_none() {
                contributions[i].marginal_contribution = contributions[i].contribution;
            }
            if i != keeper {
                contributions[i].contribution = Some(0.0);
                contributions[i].hypothesis = Some(match &contributions[i].hypothesis {
                    Some(existing) => format!("{existing}; {note}"),
                    None => note.into(),
                });
            }
        }
    }
}

pub fn score(
    contributions: &mut [FieldContribution],
    config: &MatchConfig,
    prior_odds: f64,
) -> Result<f64, String> {
    if config.m_probabilities.is_empty() || config.u_probabilities.is_empty() {
        return Err("Calibrate before scoring.".into());
    }
    if config.parameter_version != SCORING_PARAMETER_VERSION {
        return Err(
            "Scoring parameters are from an invalidated calibration; recalibrate before scoring."
                .into(),
        );
    }
    let zero = [
        "mrn_difference_not_blanket_veto",
        "house_number_conflict",
        "street_only_not_proof",
        "unit_conflict_not_veto",
    ];
    for c in contributions.iter_mut() {
        if c.missing || c.non_scoring {
            continue;
        }
        if c.outcome
            .as_deref()
            .map(|o| zero.contains(&o))
            .unwrap_or(false)
        {
            c.marginal_contribution = Some(0.0);
            c.contribution = Some(0.0);
            continue;
        }
        let level = scored_level(&c.comparison);
        let mut m = config.m_probabilities[&c.field][level];
        let mut u = config.u_probabilities[&c.field][level].max(1e-6);
        if c.field == "sex" && level == "agreement" {
            m = m.min(0.65);
            u = u.max(0.45);
        }
        if c.field == "identifier"
            && c.hypothesis
                .as_deref()
                .map(|h| h.starts_with("short qualified"))
                .unwrap_or(false)
        {
            m = m.min(0.2);
            u = u.max(0.75);
        }
        c.m_probability = Some(m);
        c.u_probability = Some(u);
        c.contribution = Some((m / u).ln());
        c.marginal_contribution = c.contribution;
    }
    collapse_dependent_group(contributions, &["given_name", "family_name"]);
    collapse_dependent_group(contributions, &["address", "city", "postal_code"]);
    Ok(prior_odds
        + contributions
            .iter()
            .filter_map(|c| c.contribution)
            .filter(|v| *v != 0.0)
            .sum::<f64>())
}

pub fn link_eligible(contributions: &[FieldContribution]) -> bool {
    let present: BTreeSet<&str> = contributions
        .iter()
        .filter(|c| {
            !c.missing
                && matches!(scored_level(&c.comparison), "agreement" | "partial")
                && c.contribution.map(|v| v > 0.0).unwrap_or(false)
        })
        .map(|c| c.field.as_str())
        .collect();
    present.iter().any(|f| *f != "sex" && *f != "identifier")
}

pub fn compare_pair(
    candidate: &Candidate,
    by_id: &BTreeMap<String, NormalizedPerson>,
    config: &MatchConfig,
    prior_odds: f64,
) -> Result<MatchResult, String> {
    let a = &by_id[&candidate.left];
    let b = &by_id[&candidate.right];
    let mut contributions = compare(a, b, config)?;
    let raw = score(&mut contributions, config, prior_odds)?;
    let eligible = link_eligible(&contributions);
    let diagnostics = pair_diagnostics(&contributions);
    let decision = decide(
        raw,
        config.link_threshold,
        config.review_threshold,
        eligible,
        &diagnostics,
    );
    let mut labels: Vec<String> = candidate.labels.iter().cloned().collect();
    labels.sort();
    Ok(MatchResult {
        left: candidate.left.clone(),
        right: candidate.right.clone(),
        blocking_passes: labels,
        raw_score: raw,
        decision,
        contributions,
        algorithm_version: ALGORITHM_VERSION.into(),
        automatic_linking_enabled: false,
        left_source: a.record.source.clone(),
        right_source: b.record.source.clone(),
        route: "no_automatic_execution".into(),
        diagnostics: Some(diagnostics),
        score_scale: "uncalibrated_log_odds".into(),
        calibrated_probability: None,
    })
}

pub fn compare_default(
    a: &NormalizedPerson,
    b: &NormalizedPerson,
) -> Result<Vec<FieldContribution>, String> {
    compare(a, b, &default_config())
}
