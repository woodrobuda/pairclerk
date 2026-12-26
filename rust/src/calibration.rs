// Copyright 2026 Roy Woods
use crate::compare::initialize_parameters;
use crate::config::{MatchConfig, FIELDS, LEVELS};
use crate::models::{scored_level, FieldContribution};
use serde_json::{json, Value};

pub const SMOOTHING: f64 = 0.25;

pub fn calibrate(
    examples: &[(Vec<FieldContribution>, bool)],
    config: &MatchConfig,
) -> (MatchConfig, Value) {
    let mut cfg = initialize_parameters(config);
    let mut pi = (examples.iter().filter(|(_, label)| *label).count() as f64 + 1.0)
        / (examples.len() as f64 + 2.0);
    for _ in 0..cfg.calibration_iterations {
        let mut responsibilities = Vec::with_capacity(examples.len());
        for (contributions, label) in examples {
            let mut match_terms = Vec::new();
            for c in contributions {
                if !c.missing && !c.non_scoring {
                    let level = scored_level(&c.comparison);
                    match_terms.push(
                        cfg.m_probabilities[&c.field][level] / cfg.u_probabilities[&c.field][level],
                    );
                }
            }
            let _posterior = if match_terms.is_empty() {
                pi
            } else {
                let prod: f64 = match_terms.iter().product();
                1.0 / (1.0 + ((1.0 - pi) / pi) / prod)
            };
            // Python: responsibility = float(label) if label is not None else posterior
            // All examples here are labeled.
            responsibilities.push(if *label { 1.0 } else { 0.0 });
        }
        pi = (responsibilities.iter().sum::<f64>() / responsibilities.len() as f64)
            .clamp(0.001, 0.999);
        let mut m = BTreeMapLike::new();
        let mut u = BTreeMapLike::new();
        for field in FIELDS {
            let mut m_counts: std::collections::BTreeMap<String, f64> = LEVELS
                .iter()
                .map(|level| ((*level).to_string(), SMOOTHING))
                .collect();
            let mut u_counts = m_counts.clone();
            let mut m_total = 3.0 * SMOOTHING;
            let mut u_total = 3.0 * SMOOTHING;
            for ((contributions, _), gamma) in examples.iter().zip(responsibilities.iter()) {
                for c in contributions {
                    if c.field != field || c.missing || c.non_scoring {
                        continue;
                    }
                    let level = scored_level(&c.comparison).to_string();
                    *m_counts.get_mut(&level).unwrap() += *gamma;
                    *u_counts.get_mut(&level).unwrap() += 1.0 - *gamma;
                    m_total += *gamma;
                    u_total += 1.0 - *gamma;
                }
            }
            m.insert(
                field.to_string(),
                LEVELS
                    .iter()
                    .map(|level| ((*level).to_string(), m_counts[*level] / m_total))
                    .collect(),
            );
            u.insert(
                field.to_string(),
                LEVELS
                    .iter()
                    .map(|level| ((*level).to_string(), u_counts[*level] / u_total))
                    .collect(),
            );
        }
        cfg.m_probabilities = m;
        cfg.u_probabilities = u;
    }
    let pi_rounded = (pi * 1e10).round() / 1e10;
    (
        cfg,
        json!({
            "pairs": examples.len(),
            "labeled": examples.len(),
            "matching_fraction_last_em": pi_rounded,
            "iterations": config.calibration_iterations,
            "smoothing": SMOOTHING,
            "note": "EM on synthetic examples; raw score is log-odds, not calibrated match probability.",
        }),
    )
}

type BTreeMapLike = std::collections::BTreeMap<String, std::collections::BTreeMap<String, f64>>;
