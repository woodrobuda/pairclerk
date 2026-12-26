// Copyright 2026 Roy Woods
//! Advisory, read-only AI access. Off unless compiled with `--features ai` AND
//! REPO_AI_ENABLED=1. REPO_AI_DISABLED=1 always wins. The matcher never calls a model.
use serde_json::{json, Value};

pub const ENABLE_VAR: &str = "REPO_AI_ENABLED";
pub const DISABLE_VAR: &str = "REPO_AI_DISABLED";
pub const EXIT_DISABLED: i32 = 3;
pub const DISABLED_MESSAGE: &str = "AI access is disabled. Set REPO_AI_ENABLED=1 (and leave REPO_AI_DISABLED unset) to enable it; REPO_AI_DISABLED=1 always keeps it off. Nothing was started and no model was contacted.";

fn truthy(value: &str) -> bool {
    matches!(
        value.trim().to_lowercase().as_str(),
        "1" | "true" | "yes" | "on"
    )
}

fn explicit_false(value: &str) -> bool {
    matches!(
        value.trim().to_lowercase().as_str(),
        "" | "0" | "false" | "no" | "off"
    )
}

pub fn ai_enabled() -> bool {
    let disabled = std::env::var(DISABLE_VAR).unwrap_or_default();
    if !explicit_false(&disabled) {
        return false;
    }
    truthy(&std::env::var(ENABLE_VAR).unwrap_or_default())
}

pub fn require_enabled() -> Result<(), String> {
    if ai_enabled() {
        Ok(())
    } else {
        Err(DISABLED_MESSAGE.into())
    }
}

pub fn matcher_configuration() -> Value {
    json!({
        "algorithm_version": crate::config::ALGORITHM_VERSION,
        "normalization_version": crate::config::NORMALIZATION_VERSION,
        "automatic_linking": false,
        "score_scale": "uncalibrated_log_odds",
        "matcher_calls_model": false,
        "notes": [
            "Automatic linking is off and cannot be enabled by configuration.",
            "The matcher never calls an AI model.",
            "AI explanations are advisory and read-only.",
        ]
    })
}

pub fn explain_pair_fields(contributions: &[crate::models::FieldContribution]) -> Value {
    let agreed: Vec<_> = contributions
        .iter()
        .filter(|c| crate::models::scored_level(&c.comparison) == "agreement")
        .map(|c| c.field.clone())
        .collect();
    let disagreed: Vec<_> = contributions
        .iter()
        .filter(|c| crate::models::scored_level(&c.comparison) == "disagreement")
        .map(|c| c.field.clone())
        .collect();
    json!({
        "agreed_fields": agreed,
        "disagreed_fields": disagreed,
        "contributions": contributions,
        "advisory_only": true,
        "human_must_approve": true,
    })
}

pub fn draft_rationale(contributions: &[crate::models::FieldContribution], score: f64) -> String {
    let explanation = explain_pair_fields(contributions);
    format!(
        "Draft clerical rationale (advisory, not a decision): raw uncalibrated score {score:.3}. Agreed fields: {}. Disagreed fields: {}. A named reviewer must accept or reject.",
        explanation["agreed_fields"], explanation["disagreed_fields"]
    )
}

pub fn review_priority(score: f64, decision: &str) -> Value {
    json!({
        "suggested_priority": if decision == "link_candidate" { "high" } else if score >= 0.0 { "normal" } else { "low" },
        "advisory_only": true,
        "does_not_change_queue": true,
    })
}

pub fn evaluation_summary(counts: &Value) -> Value {
    json!({
        "advisory_only": true,
        "automatic_merges_executed": 0,
        "counts": counts,
        "note": "Synthetic review batch summary. Scores are uncalibrated log-odds.",
    })
}

#[cfg(feature = "ai")]
pub async fn complete_openai_compatible(prompt: &str) -> Result<String, String> {
    require_enabled()?;
    let base = std::env::var("REPO_AI_BASE_URL").unwrap_or_default();
    let model = std::env::var("REPO_AI_MODEL").unwrap_or_default();
    if base.is_empty() || model.is_empty() {
        return Err("REPO_AI_BASE_URL and REPO_AI_MODEL must both be set".into());
    }
    let url = url::Url::parse(&base).map_err(|e| e.to_string())?;
    let host = url.host_str().unwrap_or("");
    let loopback = matches!(host, "127.0.0.1" | "localhost" | "::1");
    if !loopback {
        return Err("pairclerk accepts only local (loopback) model endpoints".into());
    }
    let client = reqwest::Client::new();
    let endpoint = format!("{}/chat/completions", base.trim_end_matches('/'));
    let mut req = client.post(endpoint).json(&json!({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 800,
        "stream": false
    }));
    if let Ok(key) = std::env::var("REPO_AI_API_KEY") {
        if !key.is_empty() {
            req = req.bearer_auth(key);
        }
    }
    let response = req.send().await.map_err(|e| e.to_string())?;
    if !response.status().is_success() {
        return Err(format!("model backend returned HTTP {}", response.status()));
    }
    let body: Value = response.json().await.map_err(|e| e.to_string())?;
    Ok(body["choices"][0]["message"]["content"]
        .as_str()
        .unwrap_or("")
        .to_string())
}

pub fn mcp_tools() -> Value {
    json!([
        {"name": "matcher_configuration", "read_only": true},
        {"name": "open_review_queue", "read_only": true},
        {"name": "explain_review", "read_only": true},
        {"name": "decision_history", "read_only": true},
        {"name": "evaluation_metrics", "read_only": true},
        {"name": "pair_explanation", "read_only": true},
        {"name": "draft_rationale", "read_only": true},
        {"name": "review_priority", "read_only": true}
    ])
}

pub const CHAT_PAGE: &str = r#"<!doctype html><html lang="en"><head><meta charset="utf-8"><title>pairclerk AI assistant</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body><h1>pairclerk AI assistant</h1>
<p>Read-only and advisory. Synthetic data, research use only, not for clinical use. Nothing is changed from here.</p>
<p>The matcher never calls a model. Automatic linking stays off.</p>
</body></html>"#;
