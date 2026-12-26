// Copyright 2026 Roy Woods
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const ALGORITHM_VERSION: &str = "pairclerk-fellegi-sunter-0.2";
pub const NORMALIZATION_VERSION: &str = "pairclerk-normalization-0.3";
pub const SCORING_PARAMETER_VERSION: &str = "pairclerk-parameters-0.2-dependence-bound";

pub const FIELDS: [&str; 8] = [
    "identifier",
    "birth_date",
    "given_name",
    "family_name",
    "address",
    "city",
    "postal_code",
    "sex",
];
pub const LEVELS: [&str; 3] = ["agreement", "partial", "disagreement"];

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MatchConfig {
    pub link_threshold: f64,
    pub review_threshold: f64,
    pub automatic_linking: bool,
    pub use_nysiis: bool,
    pub candidate_cap_per_record: usize,
    pub calibration_iterations: usize,
    pub m_probabilities: BTreeMap<String, BTreeMap<String, f64>>,
    pub u_probabilities: BTreeMap<String, BTreeMap<String, f64>>,
    pub source_id: String,
    pub parameter_version: String,
    pub enable_name_order_hypothesis: bool,
    pub name_suffixes: Vec<(String, String, String)>,
    pub transliteration_mappings: Vec<(String, String, String)>,
    pub name_frequency_estimates: BTreeMap<String, i64>,
}

impl Default for MatchConfig {
    fn default() -> Self {
        Self {
            link_threshold: 9.0,
            review_threshold: 0.0,
            automatic_linking: false,
            use_nysiis: true,
            candidate_cap_per_record: 25,
            calibration_iterations: 150,
            m_probabilities: BTreeMap::new(),
            u_probabilities: BTreeMap::new(),
            source_id: "seeded-synthetic-calibration-v1".into(),
            parameter_version: String::new(),
            enable_name_order_hypothesis: true,
            name_suffixes: Vec::new(),
            transliteration_mappings: Vec::new(),
            name_frequency_estimates: BTreeMap::new(),
        }
    }
}

impl MatchConfig {
    pub fn missing_data_penalty(&self) -> f64 {
        0.0
    }
}

pub static DEFAULT_CONFIG: MatchConfig = MatchConfig {
    link_threshold: 9.0,
    review_threshold: 0.0,
    automatic_linking: false,
    use_nysiis: true,
    candidate_cap_per_record: 25,
    calibration_iterations: 150,
    m_probabilities: BTreeMap::new(),
    u_probabilities: BTreeMap::new(),
    source_id: String::new(),
    parameter_version: String::new(),
    enable_name_order_hypothesis: true,
    name_suffixes: Vec::new(),
    transliteration_mappings: Vec::new(),
    name_frequency_estimates: BTreeMap::new(),
};

pub fn default_config() -> MatchConfig {
    MatchConfig::default()
}
