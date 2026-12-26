// Copyright 2026 Roy Woods
use crate::compare::edit_distance;
use crate::models::{FieldContribution, IdentifierAssessment, NormalizedPerson, Person};
use crate::normalize::{is_format_or_space, is_nonspacing_mark};
use std::collections::BTreeSet;
use unicode_normalization::UnicodeNormalization;

pub const TYPO_LEVEL_ENABLED: bool = false;
pub const GOVERNMENT_ID_TYPES: [&str; 3] = ["ssn", "passport", "driver_license"];
const SSN_SYSTEM: &str = "urn:pairclerk:namespace:us-ssn";
const MIN_PATTERN_LENGTH: usize = 5;

fn type_code(raw_type: &str) -> &'static str {
    match raw_type {
        "SSN" | "SOCIAL" | "SOCIAL_SECURITY" | "SSN9" | "US_SSN" => "ssn",
        "MRN" | "MEDICAL_RECORD" | "MEDICAL_RECORD_NUMBER" => "mrn",
        "PASSPORT" | "PPT" => "passport",
        "DL" | "DRIVER_LICENSE" | "DRIVERS_LICENSE" | "DRIVER_LICENCE" => "driver_license",
        "ENTERPRISE" | "ENTERPRISE_ID" | "EID" => "enterprise_id",
        "SYNTHETIC" => "synthetic",
        "LEGACY" | "LEGACY_FILE_ID" | "LEGACY_PROCESS_KEY" => "legacy",
        "" => "absent",
        _ => "other",
    }
}

fn placeholders() -> BTreeSet<&'static str> {
    [
        "0",
        "00",
        "000",
        "0000",
        "00000",
        "000000",
        "0000000",
        "00000000",
        "000000000",
        "1",
        "11",
        "111",
        "1111",
        "11111",
        "111111",
        "1111111",
        "11111111",
        "111111111",
        "9",
        "99",
        "999",
        "9999",
        "99999",
        "999999",
        "9999999",
        "99999999",
        "999999999",
        "1234",
        "12345",
        "123456",
        "1234567",
        "12345678",
        "123456789",
        "1234567890",
        "078051120",
        "219099999",
        "na",
        "n/a",
        "none",
        "null",
        "nil",
        "unknown",
        "unk",
        "test",
        "testing",
        "xxxx",
        "xxxxx",
        "xxxxxx",
        "xxx",
        "xx",
        "x",
        "placeholder",
        "temp",
        "tmp",
        "notavailable",
        "notapplicable",
        "anonymous",
        "abc",
    ]
    .into_iter()
    .collect()
}

fn meaningful(value: &str) -> String {
    let kept: String = value
        .nfc()
        .filter(|c| !is_format_or_space(*c))
        .collect::<String>()
        .trim()
        .to_string();
    if !kept.is_empty() && kept.chars().all(is_nonspacing_mark) {
        return String::new();
    }
    kept
}

fn ascii_digits(value: &str) -> String {
    value
        .chars()
        .filter(|c| c.is_ascii() && c.is_ascii_digit())
        .collect()
}

fn ssn_digit_body(value: &str) -> Option<String> {
    let mut digits = String::new();
    for character in value.chars() {
        if character.is_ascii() && character.is_ascii_digit() {
            digits.push(character);
        } else if matches!(character, '-' | ' ' | '.') {
            continue;
        } else {
            return None;
        }
    }
    Some(digits)
}

fn sequential_digits(value: &str) -> bool {
    if value.len() < 4 || !value.chars().all(|c| c.is_ascii_digit()) {
        return false;
    }
    let digits: Vec<i32> = value
        .chars()
        .map(|c| c.to_digit(10).unwrap() as i32)
        .collect();
    let ascending = digits.windows(2).all(|w| w[1] - w[0] == 1);
    let descending = digits.windows(2).all(|w| w[0] - w[1] == 1);
    ascending || descending
}

fn placeholder(key: &str) -> bool {
    let folded = key.to_lowercase();
    let folded = folded.trim();
    let compact: String = folded.chars().filter(|c| c.is_alphanumeric()).collect();
    let digits = ascii_digits(&compact);
    let mut candidates = BTreeSet::new();
    candidates.insert(folded.to_string());
    candidates.insert(compact.clone());
    if !digits.is_empty() && digits == compact {
        candidates.insert(digits.clone());
    }
    let known = placeholders();
    if candidates.iter().any(|c| known.contains(c.as_str())) {
        return true;
    }
    if compact.len() >= 2 && compact.chars().collect::<BTreeSet<_>>().len() == 1 {
        return true;
    }
    !digits.is_empty()
        && digits == compact
        && (sequential_digits(&digits) || digits.chars().collect::<BTreeSet<_>>().len() == 1)
}

fn ssn_structurally_valid(digits: &str) -> bool {
    if digits.len() != 9 || placeholder(digits) {
        return false;
    }
    let area = &digits[..3];
    let group = &digits[3..5];
    let serial = &digits[5..];
    if area == "000" || area == "666" || area.starts_with('9') {
        return false;
    }
    !(group == "00" || serial == "0000")
}

fn structured(type_code: &str, key: &str, explicit_system: bool, ssn_valid: bool) -> bool {
    if key.is_empty() || key.len() < MIN_PATTERN_LENGTH || placeholder(key) {
        return false;
    }
    if type_code == "ssn" {
        return ssn_valid;
    }
    let has_alpha = key.chars().any(|c| c.is_alphabetic());
    let has_digit = key.chars().any(|c| c.is_ascii() && c.is_ascii_digit());
    if has_alpha && has_digit {
        return true;
    }
    explicit_system && key.len() >= 8 && (has_alpha || has_digit)
}

fn assessment(
    type_code: String,
    system: String,
    assigner: Option<String>,
    value_form: String,
    quality_state: String,
    trust_tier: String,
    block_exact: bool,
    scope_label: String,
    mut reason_codes: Vec<String>,
    normalized_key: Option<String>,
) -> IdentifierAssessment {
    reason_codes.sort();
    reason_codes.dedup();
    IdentifierAssessment {
        type_code,
        system,
        assigner,
        value_form,
        quality_state,
        trust_tier,
        block_exact,
        scope_label,
        reason_codes,
        normalized_key,
        authenticity_claimed: false,
    }
}

pub fn assess_identifier(person: &Person) -> IdentifierAssessment {
    let raw_type = person
        .identifier_type
        .as_deref()
        .unwrap_or("")
        .trim()
        .to_uppercase();
    let type_code = type_code(&raw_type);
    let explicit_system = person
        .identifier_system
        .as_deref()
        .unwrap_or("")
        .trim()
        .to_string();
    let assigner = person
        .identifier_assigner
        .as_deref()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let (system, scope_label) = if type_code == "ssn" {
        (SSN_SYSTEM.to_string(), "SSN".to_string())
    } else if !explicit_system.is_empty() {
        (
            explicit_system.clone(),
            format!(
                "{}@{}",
                if raw_type.is_empty() {
                    type_code.to_uppercase()
                } else {
                    raw_type.clone()
                },
                explicit_system
            ),
        )
    } else {
        (
            if raw_type.is_empty() {
                String::new()
            } else {
                format!("urn:pairclerk:namespace:{}", raw_type.to_lowercase())
            },
            raw_type.clone(),
        )
    };
    let raw = person.identifier.clone().unwrap_or_default();
    let meaningful = meaningful(&raw);
    if meaningful.is_empty() {
        return assessment(
            "absent".into(),
            String::new(),
            assigner,
            "absent".into(),
            "absent".into(),
            "non_scoring".into(),
            false,
            String::new(),
            vec!["absent".into()],
            None,
        );
    }
    let key = meaningful.to_lowercase();
    let ssn_digits = if type_code == "ssn" {
        ssn_digit_body(&meaningful)
    } else {
        None
    };
    let ssn_valid = ssn_digits
        .as_ref()
        .map(|d| !d.is_empty() && ssn_structurally_valid(d))
        .unwrap_or(false);
    let declared = person.identifier_form.as_deref();
    let mut reasons = Vec::new();
    let value_form = if type_code == "ssn" && ssn_digits.as_ref().map(|d| d.len()) == Some(4) {
        reasons.push(if declared.is_none() || declared == Some("full") {
            "coerced_partial_not_full".into()
        } else {
            "partial_not_full".into()
        });
        "partial_last4".into()
    } else if declared == Some("partial_last4") {
        reasons.push("partial_not_full".into());
        "partial_last4".into()
    } else if declared == Some("partial_other") {
        reasons.push("partial_not_full".into());
        "partial_other".into()
    } else if type_code == "ssn" && !ssn_valid {
        reasons.push("malformed_ssn".into());
        if ssn_digits.is_some() {
            "partial_other".into()
        } else {
            "unknown".into()
        }
    } else {
        "full".into()
    };
    if key.chars().count() < MIN_PATTERN_LENGTH {
        reasons.push("short_token".into());
    }
    if placeholder(&key) || ssn_digits.as_ref().map(|d| placeholder(d)).unwrap_or(false) {
        reasons.push("placeholder".into());
    }
    let comparison_key = if type_code == "ssn" {
        ssn_digits.clone().unwrap_or_else(|| key.clone())
    } else {
        key.clone()
    };
    let scoped = if type_code == "ssn" {
        true
    } else if type_code == "mrn" {
        if explicit_system.is_empty() {
            reasons.push("issuer_unscoped".into());
            false
        } else {
            true
        }
    } else if !raw_type.is_empty() || !explicit_system.is_empty() {
        true
    } else {
        reasons.push("issuer_unscoped".into());
        false
    };
    let pattern_ok = structured(
        type_code,
        &comparison_key,
        !explicit_system.is_empty(),
        ssn_valid,
    );
    if !pattern_ok
        && !reasons.iter().any(|r| r == "placeholder")
        && !reasons.iter().any(|r| r == "short_token")
    {
        reasons.push("length_not_strength".into());
    }
    if value_form != "full" {
        reasons.push("partial_not_full".into());
    }
    let placeholder_flag = reasons.iter().any(|r| r == "placeholder");
    let partial = value_form != "full";
    let strong = scoped
        && !placeholder_flag
        && !partial
        && pattern_ok
        && !reasons.iter().any(|r| r == "malformed_ssn")
        && !reasons.iter().any(|r| r == "short_token");
    let quality = if placeholder_flag {
        "placeholder_suspected"
    } else if partial || reasons.iter().any(|r| r == "malformed_ssn") || !pattern_ok {
        "malformed"
    } else if person.identifier_verified && strong {
        reasons.push("verified_flag_not_ownership".into());
        "verified_external"
    } else {
        "structurally_valid_unverified"
    };
    reasons.push("format_not_authenticity".into());
    reasons.push("not_ownership".into());
    assessment(
        if type_code == "absent" {
            "other".into()
        } else {
            type_code.into()
        },
        system,
        assigner,
        value_form,
        quality.into(),
        if strong {
            "medium".into()
        } else {
            "non_scoring".into()
        },
        strong,
        if strong || !raw_type.is_empty() || !explicit_system.is_empty() {
            scope_label
        } else {
            String::new()
        },
        reasons,
        Some(comparison_key),
    )
}

fn quarantine_outcome(left: &IdentifierAssessment, right: &IdentifierAssessment) -> String {
    let forms = [left.value_form.as_str(), right.value_form.as_str()];
    let qualities = [left.quality_state.as_str(), right.quality_state.as_str()];
    let mut reasons: BTreeSet<&str> = BTreeSet::new();
    for r in left.reason_codes.iter().chain(right.reason_codes.iter()) {
        reasons.insert(r);
    }
    if qualities.contains(&"placeholder_suspected") || reasons.contains("placeholder") {
        return "placeholder_non_scoring".into();
    }
    if forms.contains(&"partial_last4")
        || forms.contains(&"partial_other")
        || reasons.contains("partial_not_full")
    {
        return "partial_overlap".into();
    }
    if reasons.contains("length_not_strength") || reasons.contains("short_token") {
        return "weak_identifier_non_scoring".into();
    }
    "non_scoring".into()
}

fn quarantine_hypothesis(
    outcome: &str,
    left: &IdentifierAssessment,
    right: &IdentifierAssessment,
) -> String {
    let mut reasons: BTreeSet<&str> = BTreeSet::new();
    for r in left.reason_codes.iter().chain(right.reason_codes.iter()) {
        reasons.insert(r);
    }
    if outcome == "weak_identifier_non_scoring" || reasons.contains("short_token") {
        "short qualified token only; cannot auto-link alone".into()
    } else {
        format!("outcome={outcome}; zero_positive_evidence")
    }
}

pub fn identifier_contribution(
    left: &NormalizedPerson,
    right: &NormalizedPerson,
) -> FieldContribution {
    let first = left.identifier_assessment.as_ref();
    let second = right.identifier_assessment.as_ref();
    if first.is_none()
        || second.is_none()
        || first.unwrap().quality_state == "absent"
        || second.unwrap().quality_state == "absent"
    {
        let mut c = FieldContribution::new("identifier", "missing");
        c.missing = true;
        c.outcome = Some("missing_neutral".into());
        c.hypothesis = Some("outcome=missing_neutral".into());
        return c;
    }
    let first = first.unwrap();
    let second = second.unwrap();
    let quarantined = first.trust_tier == "non_scoring"
        || second.trust_tier == "non_scoring"
        || first.value_form != "full"
        || second.value_form != "full"
        || !first.block_exact
        || !second.block_exact;
    if quarantined {
        let outcome = quarantine_outcome(first, second);
        let mut c = FieldContribution::new("identifier", "partial");
        c.non_scoring = true;
        c.hypothesis = Some(quarantine_hypothesis(&outcome, first, second));
        c.outcome = Some(outcome);
        return c;
    }
    if first.type_code != second.type_code
        || first.system != second.system
        || first.scope_label != second.scope_label
    {
        let mut c = FieldContribution::new("identifier", "disagreement");
        c.non_scoring = true;
        c.outcome = Some("namespace_mismatch".into());
        c.hypothesis = Some(
            "outcome=namespace_mismatch; cross-issuer values are not the same identifier".into(),
        );
        return c;
    }
    if first.normalized_key.is_some() && first.normalized_key == second.normalized_key {
        let mut c = FieldContribution::new("identifier", "agreement");
        c.outcome = Some("strong_agree".into());
        c.hypothesis = Some("outcome=strong_agree; format_not_authenticity; not_ownership".into());
        return c;
    }
    if first.type_code == "mrn" && second.type_code == "mrn" {
        let mut c = FieldContribution::new("identifier", "disagreement");
        c.outcome = Some("mrn_difference_not_blanket_veto".into());
        c.hypothesis = Some("outcome=mrn_difference_not_blanket_veto".into());
        return c;
    }
    if GOVERNMENT_ID_TYPES.contains(&first.type_code.as_str())
        && GOVERNMENT_ID_TYPES.contains(&second.type_code.as_str())
    {
        if !TYPO_LEVEL_ENABLED
            && first.normalized_key.is_some()
            && second.normalized_key.is_some()
            && edit_distance(
                first.normalized_key.as_ref().unwrap(),
                second.normalized_key.as_ref().unwrap(),
            ) == 1
        {
            let mut c = FieldContribution::new("identifier", "partial");
            c.non_scoring = true;
            c.outcome = Some("typo_candidate_disabled".into());
            c.hypothesis = Some("outcome=typo_candidate_disabled; review_only_not_enabled".into());
            return c;
        }
        let mut c = FieldContribution::new("identifier", "disagreement");
        c.outcome = Some("hard_disagree".into());
        c.hypothesis = Some("outcome=hard_disagree; same_system_full_identifier".into());
        return c;
    }
    let mut c = FieldContribution::new("identifier", "disagreement");
    c.outcome = Some("scoped_value_disagreement".into());
    c.hypothesis = Some("outcome=scoped_value_disagreement".into());
    c
}
