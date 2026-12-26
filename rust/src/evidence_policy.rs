// Copyright 2026 Roy Woods
use crate::models::{scored_level, FieldContribution};
use serde_json::{json, Map, Value};

pub const POLICY_VERSION: &str = "pairclerk-identifier-policy-0.1-pending-calibration";
pub const ID_QUALITY_RULESET: &str = "pairclerk-id-quality-0.1";
pub const MIN_LINK_CLASSES: usize = 2;

fn comparison<'a>(contributions: &'a [FieldContribution], field: &str) -> Option<&'a str> {
    contributions
        .iter()
        .find(|c| c.field == field)
        .map(|c| scored_level(&c.comparison))
}

fn twin_like(contributions: &[FieldContribution]) -> bool {
    let birth = comparison(contributions, "birth_date");
    let family = comparison(contributions, "family_name");
    let given = comparison(contributions, "given_name");
    let address = comparison(contributions, "address");
    match (birth, family, given, address) {
        (Some(birth), Some(family), Some(given), Some(address)) => {
            birth == "agreement"
                && (family == "agreement" || family == "partial")
                && (address == "agreement" || address == "partial")
                && given != "agreement"
        }
        _ => false,
    }
}

fn household(contributions: &[FieldContribution]) -> bool {
    let family = comparison(contributions, "family_name");
    let given = comparison(contributions, "given_name");
    let address = comparison(contributions, "address");
    let birth = comparison(contributions, "birth_date");
    if family != Some("agreement") || address != Some("agreement") || given == Some("agreement") {
        return false;
    }
    birth != Some("agreement")
}

pub fn pair_diagnostics(contributions: &[FieldContribution]) -> Value {
    let mut support = 0.0;
    let mut contradiction = 0.0;
    let mut availability = Map::new();
    let mut positive_fields = std::collections::BTreeSet::new();
    for contribution in contributions {
        let level = scored_level(&contribution.comparison);
        let state = if contribution.missing {
            "missing_neutral"
        } else if contribution.non_scoring {
            "non_scoring"
        } else {
            "scorable"
        };
        availability.insert(
            contribution.field.clone(),
            json!({
                "state": state,
                "level": level,
                "outcome": contribution.outcome,
            }),
        );
        let Some(weight) = contribution.contribution else {
            continue;
        };
        if weight > 0.0 && contribution.field != "sex" {
            support += weight;
            positive_fields.insert(contribution.field.clone());
        } else if weight < 0.0 {
            contradiction += weight;
        }
    }
    let mut classes = Vec::new();
    if positive_fields.contains("given_name") || positive_fields.contains("family_name") {
        classes.push("name_identity");
    }
    if positive_fields.contains("birth_date") {
        classes.push("dob");
    }
    if positive_fields.contains("address")
        || positive_fields.contains("city")
        || positive_fields.contains("postal_code")
    {
        classes.push("geo");
    }
    let identifier = contributions.iter().find(|c| c.field == "identifier");
    if let Some(identifier) = identifier {
        if identifier.outcome.as_deref() == Some("strong_agree")
            && identifier.contribution.unwrap_or(0.0) > 0.0
        {
            classes.push("identifier_namespace");
        }
    }
    let hard_conflict = identifier
        .map(|i| i.outcome.as_deref() == Some("hard_disagree"))
        .unwrap_or(false);
    let mrn_difference = identifier
        .map(|i| i.outcome.as_deref() == Some("mrn_difference_not_blanket_veto"))
        .unwrap_or(false);
    let classes_present = classes.len();
    json!({
        "policy_version": POLICY_VERSION,
        "id_quality_ruleset": ID_QUALITY_RULESET,
        "score_scale": "uncalibrated_log_odds",
        "calibrated_probability": Value::Null,
        "support": support,
        "contradiction": contradiction,
        "positive_support_excludes_absolute_conflicts": true,
        "sex_excluded_from_support": true,
        "availability": availability,
        "independent_support_classes": classes,
        "independent_class_count": classes_present,
        "name_fields_are_one_class": true,
        "geo_fields_are_one_class": true,
        "thin_evidence": classes_present < MIN_LINK_CLASSES,
        "thin_evidence_policy": "pending_calibration_min_two_independent_classes",
        "hard_identifier_conflict": hard_conflict,
        "mrn_difference_not_blanket_veto": mrn_difference,
        "twin_like": twin_like(contributions),
        "household_ambiguity": household(contributions),
        "automatic_linking": false,
        "notes": [
            "Raw score is an uncalibrated sum of log(m/u) weights plus the supplied prior term.",
            "The sum is not renormalized when fields are missing, and it is not a probability.",
            "A format-valid identifier is not treated as issued or owned.",
            "Twin-like and household flags are link gates, not clinical determinations or merges.",
        ],
    })
}

pub fn decide(
    raw: f64,
    link_threshold: f64,
    review_threshold: f64,
    eligible: bool,
    diagnostics: &Value,
) -> String {
    let blocked = !eligible
        || diagnostics["support"].as_f64().unwrap_or(0.0) <= 0.0
        || diagnostics["thin_evidence"].as_bool().unwrap_or(true)
        || diagnostics["hard_identifier_conflict"]
            .as_bool()
            .unwrap_or(false)
        || diagnostics["twin_like"].as_bool().unwrap_or(false)
        || diagnostics["household_ambiguity"]
            .as_bool()
            .unwrap_or(false);
    if !blocked && raw >= link_threshold {
        "link_candidate".into()
    } else if raw >= review_threshold {
        "review".into()
    } else {
        "non_match".into()
    }
}

pub fn public_diagnostics(diagnostics: Option<&Value>) -> Value {
    fn walk(value: &Value) -> Value {
        match value {
            Value::Object(map) => {
                let mut out = Map::new();
                for (key, item) in map {
                    if matches!(
                        key.as_str(),
                        "normalized_key"
                            | "raw_value"
                            | "identifier_value"
                            | "plaintext"
                            | "identifier"
                    ) {
                        continue;
                    }
                    out.insert(key.clone(), walk(item));
                }
                Value::Object(out)
            }
            Value::Array(items) => Value::Array(items.iter().map(walk).collect()),
            other => other.clone(),
        }
    }
    match diagnostics {
        Some(value) => walk(value),
        None => json!({}),
    }
}
