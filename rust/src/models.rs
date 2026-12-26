// Copyright 2026 Roy Woods
use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct NameObservation {
    pub text: String,
    #[serde(default)]
    pub given: Vec<String>,
    pub family: Option<String>,
    pub use_: Option<String>,
    pub period_start: Option<NaiveDate>,
    pub period_end: Option<NaiveDate>,
    pub provenance: String,
    pub observed_at: Option<String>,
}

impl NameObservation {
    pub fn from_person(given: &str, family: &str, provenance: String) -> Self {
        let text = format!("{given} {family}").trim().to_string();
        Self {
            text,
            given: if given.is_empty() {
                Vec::new()
            } else {
                vec![given.to_string()]
            },
            family: if family.is_empty() {
                None
            } else {
                Some(family.to_string())
            },
            use_: Some("official".into()),
            period_start: None,
            period_end: None,
            provenance,
            observed_at: None,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Person {
    pub record_id: String,
    #[serde(default = "default_tenant")]
    pub tenant: String,
    #[serde(default = "default_source")]
    pub source: String,
    #[serde(default)]
    pub given_name: String,
    #[serde(default)]
    pub family_name: String,
    pub date_of_birth: Option<NaiveDate>,
    #[serde(default)]
    pub scenario: String,
    #[serde(default)]
    pub sex: String,
    #[serde(default)]
    pub address: String,
    #[serde(default)]
    pub city: String,
    #[serde(default)]
    pub region: String,
    #[serde(default)]
    pub postal_code: String,
    pub identifier_type: Option<String>,
    pub identifier: Option<String>,
    pub identifier_system: Option<String>,
    pub identifier_assigner: Option<String>,
    pub identifier_form: Option<String>,
    #[serde(default)]
    pub identifier_verified: bool,
}

fn default_tenant() -> String {
    "experiment".into()
}
fn default_source() -> String {
    "synthetic".into()
}

impl Person {
    pub fn new(
        record_id: impl Into<String>,
        given: impl Into<String>,
        family: impl Into<String>,
    ) -> Self {
        Self {
            record_id: record_id.into(),
            tenant: default_tenant(),
            source: default_source(),
            given_name: given.into(),
            family_name: family.into(),
            date_of_birth: None,
            scenario: String::new(),
            sex: String::new(),
            address: String::new(),
            city: String::new(),
            region: String::new(),
            postal_code: String::new(),
            identifier_type: None,
            identifier: None,
            identifier_system: None,
            identifier_assigner: None,
            identifier_form: None,
            identifier_verified: false,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct IdentifierAssessment {
    pub type_code: String,
    pub system: String,
    pub assigner: Option<String>,
    pub value_form: String,
    pub quality_state: String,
    pub trust_tier: String,
    pub block_exact: bool,
    pub scope_label: String,
    pub reason_codes: Vec<String>,
    pub normalized_key: Option<String>,
    pub authenticity_claimed: bool,
}

impl IdentifierAssessment {
    pub fn public_dict(&self) -> serde_json::Value {
        serde_json::json!({
            "type_code": self.type_code,
            "system": self.system,
            "assigner": self.assigner,
            "value_form": self.value_form,
            "quality_state": self.quality_state,
            "trust_tier": self.trust_tier,
            "block_exact": self.block_exact,
            "scope_label": self.scope_label,
            "reason_codes": self.reason_codes,
            "authenticity_claimed": false,
            "format_is_not_authenticity": true,
            "ownership_claimed": false,
        })
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct NameParse {
    pub kind: String,
    pub given_tokens: Vec<String>,
    pub family_tokens: Vec<String>,
    pub provenance: String,
    pub hypothesis: String,
}

#[derive(Clone, Debug)]
pub struct NormalizedPerson {
    pub record: Person,
    pub given_name: String,
    pub family_name: String,
    pub date_of_birth: Option<NaiveDate>,
    pub sex: String,
    pub street_key: String,
    pub house_number: String,
    pub unit: String,
    pub city: String,
    pub postal_code: String,
    pub identifier: Option<(String, String, String)>,
    pub nysiis_name: String,
    pub name_history: Vec<NameObservation>,
    pub name_keys: Vec<NameParse>,
    pub identifier_assessment: Option<IdentifierAssessment>,
}

#[derive(Clone, Debug, Serialize, Deserialize, Default)]
pub struct FieldContribution {
    pub field: String,
    pub comparison: String,
    pub m_probability: Option<f64>,
    pub u_probability: Option<f64>,
    pub contribution: Option<f64>,
    #[serde(default)]
    pub missing: bool,
    pub hypothesis: Option<String>,
    #[serde(default)]
    pub non_scoring: bool,
    pub outcome: Option<String>,
    pub marginal_contribution: Option<f64>,
}

impl FieldContribution {
    pub fn new(field: &str, comparison: impl Into<String>) -> Self {
        Self {
            field: field.into(),
            comparison: comparison.into(),
            ..Self::default()
        }
    }
}

#[derive(Clone, Debug)]
pub struct Candidate {
    pub left: String,
    pub right: String,
    pub labels: BTreeSet<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MatchResult {
    pub left: String,
    pub right: String,
    pub blocking_passes: Vec<String>,
    pub raw_score: f64,
    pub decision: String,
    pub contributions: Vec<FieldContribution>,
    pub algorithm_version: String,
    pub automatic_linking_enabled: bool,
    pub left_source: String,
    pub right_source: String,
    pub route: String,
    pub diagnostics: Option<serde_json::Value>,
    pub score_scale: String,
    pub calibrated_probability: Option<f64>,
}

#[derive(Clone, Debug)]
pub struct SyntheticDataset {
    pub people: Vec<Person>,
    pub labels: Vec<((String, String), bool)>,
    pub groups: Vec<Vec<String>>,
}

pub fn pair_key(a: &str, b: &str) -> (String, String) {
    if a <= b {
        (a.to_string(), b.to_string())
    } else {
        (b.to_string(), a.to_string())
    }
}

pub fn scored_level(comparison: &str) -> &str {
    comparison.split(':').next().unwrap_or(comparison)
}
