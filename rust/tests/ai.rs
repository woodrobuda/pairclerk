// Copyright 2026 Roy Woods
use pairclerk::ai::{
    ai_enabled, draft_rationale, explain_pair_fields, matcher_configuration, require_enabled,
};
use pairclerk::models::FieldContribution;

#[test]
fn ai_is_off_by_default_and_disable_always_wins() {
    std::env::remove_var("REPO_AI_ENABLED");
    std::env::remove_var("REPO_AI_DISABLED");
    assert!(!ai_enabled());
    assert!(require_enabled().is_err());
    std::env::set_var("REPO_AI_DISABLED", "1");
    assert!(!ai_enabled());
    std::env::remove_var("REPO_AI_DISABLED");
}

#[test]
fn matcher_configuration_never_enables_automatic_linking_or_model_calls() {
    let cfg = matcher_configuration();
    assert_eq!(cfg["automatic_linking"], false);
    assert_eq!(cfg["matcher_calls_model"], false);
}

#[test]
fn pair_explanation_and_draft_rationale_are_advisory() {
    let mut agreed = FieldContribution::new("family_name", "agreement:exact");
    agreed.contribution = Some(1.2);
    let disagreed = FieldContribution::new("given_name", "disagreement:different");
    let explanation = explain_pair_fields(&[agreed.clone(), disagreed.clone()]);
    assert_eq!(explanation["advisory_only"], true);
    assert_eq!(explanation["human_must_approve"], true);
    let draft = draft_rationale(&[agreed, disagreed], 1.5);
    assert!(draft.contains("advisory"));
    assert!(draft.contains("named reviewer"));
}
