// Copyright 2026 Roy Woods
use crate::blocking::generate_candidates;
use crate::compare::{compare_pair, prior};
use crate::config::MatchConfig;
use crate::models::{MatchResult, NormalizedPerson};
use std::collections::BTreeMap;

pub fn evaluate_candidates(
    people: &[NormalizedPerson],
    config: &MatchConfig,
    positive_pairs: usize,
    negative_pairs: usize,
) -> Result<(Vec<MatchResult>, Vec<serde_json::Value>, Vec<MatchResult>), String> {
    let (candidates, failures) = generate_candidates(people, config.candidate_cap_per_record)?;
    let by_id: BTreeMap<_, _> = people
        .iter()
        .map(|p| (p.record.record_id.clone(), p.clone()))
        .collect();
    let odds = prior(positive_pairs, negative_pairs);
    let mut results = Vec::new();
    for pair in candidates.keys() {
        results.push(compare_pair(&candidates[pair], &by_id, config, odds)?);
    }
    let automatic_merges = automatic(&results, config, &failures)?;
    Ok((results, failures, automatic_merges))
}

fn automatic(
    _results: &[MatchResult],
    config: &MatchConfig,
    failures: &[serde_json::Value],
) -> Result<Vec<MatchResult>, String> {
    if !config.automatic_linking {
        return Ok(Vec::new());
    }
    if std::env::var("PAIRCLERK_SYNTHETIC_AUTO_LINK")
        .ok()
        .as_deref()
        != Some("I_UNDERSTAND_SYNTHETIC_ONLY")
    {
        return Err(
            "Automatic links also require an explicit synthetic-only environment acknowledgement."
                .into(),
        );
    }
    if !failures.is_empty() {
        return Err("No automatic links while a blocking pass was capped or failed.".into());
    }
    // Baseline has no execution adapter; opt-in acknowledgements never authorize merges.
    Ok(Vec::new())
}
