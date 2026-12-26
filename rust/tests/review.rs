// Copyright 2026 Roy Woods
use axum::body::Body;
use axum::http::{Request, StatusCode};
use chrono::NaiveDate;
use http_body_util::BodyExt;
use pairclerk::config::ALGORITHM_VERSION;
use pairclerk::models::Person;
use pairclerk::models::{FieldContribution, MatchResult};
use pairclerk::repository::{
    connect, ingest_person, migrate, open_reviews, persist_match_run, resolve_distinct,
    review_merge,
};
use pairclerk::review_console::{authenticate, load_reviewers, new_user_entry};
use pairclerk::web::{router, AppState};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use tower::ServiceExt;

fn keys() {
    std::env::set_var(
        "PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY",
        "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
    );
    std::env::set_var(
        "PAIRCLERK_IDENTIFIER_HMAC_KEY",
        "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=",
    );
    std::env::set_var("PAIRCLERK_IDENTIFIER_KEY_ID", "test-key");
}

fn person(id: &str, tenant: &str, source: &str) -> Person {
    let mut p = Person::new(id, "Alan", "Smith");
    p.tenant = tenant.into();
    p.source = source.into();
    p.date_of_birth = NaiveDate::from_ymd_opt(1960, 1, 1);
    p
}

fn result(left: &str, right: &str) -> MatchResult {
    MatchResult {
        left: left.into(),
        right: right.into(),
        blocking_passes: vec!["pass2_family_key_birth".into(), "pass3_address".into()],
        raw_score: 1.5,
        decision: "review".into(),
        contributions: vec![FieldContribution::new("family_name", "agreement:exact")],
        algorithm_version: ALGORITHM_VERSION.into(),
        automatic_linking_enabled: false,
        left_source: "alpha".into(),
        right_source: "beta".into(),
        route: "no_automatic_execution".into(),
        diagnostics: None,
        score_scale: "uncalibrated_log_odds".into(),
        calibrated_probability: None,
    }
}

#[test]
fn reviewer_entries_parse_and_authenticate() {
    let (token, entry) = new_user_entry("ada", "reviewer", &["experiment".into()]).unwrap();
    let reviewers = load_reviewers(&entry).unwrap();
    let who = authenticate(&reviewers, &token).unwrap();
    assert_eq!(who.actor, "ada");
    assert!(authenticate(&reviewers, "wrong").is_none());
    assert!(load_reviewers("x:admin:experiment:00").is_err());
}

#[tokio::test]
async fn sqlite_review_console_is_tenant_scoped_and_role_checked() {
    keys();
    let db = connect("sqlite::memory:").await.unwrap();
    migrate(&db).await.unwrap();
    ingest_person(&db, &person("a", "experiment", "alpha"))
        .await
        .unwrap();
    ingest_person(&db, &person("b", "experiment", "beta"))
        .await
        .unwrap();
    persist_match_run(&db, "experiment", &[result("a", "b")], 1, 0)
        .await
        .unwrap();
    ingest_person(&db, &person("c", "other", "alpha"))
        .await
        .unwrap();
    ingest_person(&db, &person("d", "other", "beta"))
        .await
        .unwrap();
    persist_match_run(&db, "other", &[result("c", "d")], 1, 0)
        .await
        .unwrap();
    let mine = open_reviews(&db, "experiment").await.unwrap()[0].id;
    let theirs = open_reviews(&db, "other").await.unwrap()[0].id;
    let (rev_token, rev_entry) =
        new_user_entry("rev-ada", "reviewer", &["experiment".into()]).unwrap();
    let (view_token, view_entry) =
        new_user_entry("view-bo", "viewer", &["experiment".into()]).unwrap();
    let reviewers = load_reviewers(&format!("{rev_entry},{view_entry}")).unwrap();
    let state = AppState {
        db: db.clone(),
        reviewers,
        sessions: Arc::new(Mutex::new(HashMap::new())),
    };
    let app = router(state);

    async fn login(app: axum::Router, token: &str) -> String {
        let response = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/login")
                    .header("content-type", "application/x-www-form-urlencoded")
                    .body(Body::from(format!("token={token}")))
                    .unwrap(),
            )
            .await
            .unwrap();
        response.headers()["set-cookie"]
            .to_str()
            .unwrap()
            .to_string()
    }

    let cookie = login(app.clone(), &view_token).await;
    let home = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/")
                .header("cookie", cookie.split(';').next().unwrap())
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let body = String::from_utf8(
        home.into_body()
            .collect()
            .await
            .unwrap()
            .to_bytes()
            .to_vec(),
    )
    .unwrap();
    assert!(body.contains("/t/experiment/reviews"));
    assert!(!body.contains("/t/other/"));

    let other = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/t/other/reviews")
                .header("cookie", cookie.split(';').next().unwrap())
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(other.status(), StatusCode::NOT_FOUND);

    let compare = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/t/experiment/reviews/{mine}"))
                .header("cookie", cookie.split(';').next().unwrap())
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let text = String::from_utf8(
        compare
            .into_body()
            .collect()
            .await
            .unwrap()
            .to_bytes()
            .to_vec(),
    )
    .unwrap();
    assert!(text.contains("Side-by-side comparison"));
    assert!(text.contains("viewer"));
    assert!(!text.contains("/accept"));

    let forbidden = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri(format!("/t/experiment/reviews/{mine}/accept"))
                .header("cookie", cookie.split(';').next().unwrap())
                .header("content-type", "application/x-www-form-urlencoded")
                .body(Body::from("confirm=yes&reason=x&csrf=nope"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(forbidden.status(), StatusCode::FORBIDDEN);

    let rev_cookie = login(app.clone(), &rev_token).await;
    let hidden = app
        .clone()
        .oneshot(
            Request::builder()
                .uri(format!("/t/experiment/reviews/{theirs}"))
                .header("cookie", rev_cookie.split(';').next().unwrap())
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(hidden.status(), StatusCode::NOT_FOUND);

    resolve_distinct(&db, "experiment", mine, "rev-ada", "twins")
        .await
        .unwrap();
    assert!(open_reviews(&db, "experiment").await.unwrap().is_empty());

    // A second pair can still be merged by a named reviewer; automatic linking stays off.
    ingest_person(&db, &person("e", "experiment", "alpha"))
        .await
        .unwrap();
    ingest_person(&db, &person("f", "experiment", "beta"))
        .await
        .unwrap();
    persist_match_run(&db, "experiment", &[result("e", "f")], 1, 0)
        .await
        .unwrap();
    let second = open_reviews(&db, "experiment").await.unwrap()[0].id;
    review_merge(&db, "experiment", second, "rev-ada", "same person")
        .await
        .unwrap();
}

#[tokio::test]
async fn persist_rejects_automatic_links() {
    keys();
    let db = connect("sqlite::memory:").await.unwrap();
    migrate(&db).await.unwrap();
    let err = persist_match_run(&db, "experiment", &[result("a", "b")], 1, 1)
        .await
        .unwrap_err();
    assert!(err.contains("review-only"));
}
