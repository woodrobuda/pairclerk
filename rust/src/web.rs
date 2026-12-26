// Copyright 2026 Roy Woods
use crate::repository::{open_reviews, resolve_distinct, review_detail, review_merge, Database};
use crate::review_console::{authenticate, Reviewer};
use axum::extract::{Path, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::{Form, Router};
use serde::Deserialize;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

#[derive(Clone)]
pub struct AppState {
    pub db: Database,
    pub reviewers: Vec<(String, Reviewer)>,
    pub sessions: Arc<Mutex<HashMap<String, Session>>>,
}

#[derive(Clone)]
pub struct Session {
    pub actor: String,
    pub role: String,
    pub tenants: std::collections::BTreeSet<String>,
    pub csrf: String,
}

fn escape(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn page(title: &str, body: &str) -> Html<String> {
    Html(format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{}</title>\
         <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\
         <style>body{{font-family:sans-serif;margin:1.5rem}} .banner{{background:#fff3cd;padding:.5rem}}\
         table{{border-collapse:collapse}} td,th{{border:1px solid #ccc;padding:.3rem .5rem}}</style></head>\
         <body><p class=\"banner\">Synthetic data only. Research and non-clinical use only. No automatic linking.</p>\
         <h1>{}</h1>{}</body></html>",
        escape(title),
        escape(title),
        body
    ))
}

fn session_from(headers: &HeaderMap, state: &AppState) -> Option<Session> {
    let cookie = headers.get(header::COOKIE)?.to_str().ok()?;
    let sid = cookie.split(';').find_map(|part| {
        let part = part.trim();
        part.strip_prefix("ui_session=")
    })?;
    state.sessions.lock().ok()?.get(sid).cloned()
}

fn tenant_ok(session: &Session, tenant: &str) -> bool {
    let re = regex::Regex::new(r"^[A-Za-z0-9._-]{1,128}$").unwrap();
    re.is_match(tenant) && session.tenants.contains(tenant)
}

async fn login_get() -> Html<String> {
    page(
        "Sign in",
        "<form method=\"post\" action=\"/login\"><label>Sign-in token <input name=\"token\" type=\"password\"></label> <button>Sign in</button></form>",
    )
}

#[derive(Deserialize)]
struct LoginForm {
    token: String,
}

async fn login_post(State(state): State<AppState>, Form(form): Form<LoginForm>) -> Response {
    let Some(reviewer) = authenticate(&state.reviewers, &form.token) else {
        return (
            StatusCode::UNAUTHORIZED,
            page("Sign in", "<p>Invalid token.</p>"),
        )
            .into_response();
    };
    let sid = uuid::Uuid::new_v4().to_string();
    let csrf = uuid::Uuid::new_v4().to_string();
    state.sessions.lock().unwrap().insert(
        sid.clone(),
        Session {
            actor: reviewer.actor,
            role: reviewer.role,
            tenants: reviewer.tenants,
            csrf,
        },
    );
    (
        StatusCode::SEE_OTHER,
        [
            (header::LOCATION, "/".to_string()),
            (
                header::SET_COOKIE,
                format!("ui_session={sid}; HttpOnly; SameSite=Strict; Path=/"),
            ),
        ],
        "",
    )
        .into_response()
}

async fn home(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let Some(session) = session_from(&headers, &state) else {
        return Redirect::to("/login").into_response();
    };
    let mut rows = String::new();
    for tenant in &session.tenants {
        let reviews = open_reviews(&state.db, tenant).await.unwrap_or_default();
        rows.push_str(&format!(
            "<tr><td><a href=\"/t/{}/reviews\">{}</a></td><td>{}</td><td><a href=\"/t/{}/decisions\">Decision log</a></td></tr>",
            escape(tenant),
            escape(tenant),
            reviews.len(),
            escape(tenant)
        ));
    }
    page(
        "Review console",
        &format!("<p>Signed in as {} ({}). The matcher never links records automatically.</p><table><tr><th>Tenant</th><th>Open</th><th></th></tr>{}</table>", escape(&session.actor), escape(&session.role), rows),
    )
    .into_response()
}

async fn queue(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(tenant): Path<String>,
) -> Response {
    let Some(session) = session_from(&headers, &state) else {
        return Redirect::to("/login").into_response();
    };
    if !tenant_ok(&session, &tenant) {
        return (
            StatusCode::NOT_FOUND,
            page(
                "Not found",
                "<p>That record does not exist or is not visible to you.</p>",
            ),
        )
            .into_response();
    }
    let reviews = open_reviews(&state.db, &tenant).await.unwrap_or_default();
    let mut rows = String::new();
    for review in &reviews {
        rows.push_str(&format!(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{:.3}</td><td>{}</td><td><a href=\"/t/{}/reviews/{}\">Compare</a></td></tr>",
            review.id,
            escape(&review.left_external_id),
            escape(&review.right_external_id),
            review.raw_score,
            escape(&review.blocking_passes.join(", ")),
            escape(&tenant),
            review.id
        ));
    }
    page(
        &format!("Review queue: {tenant}"),
        &format!("<p>Open reviews for {} ({}), highest score first</p><table><tr><th>Review</th><th>Left</th><th>Right</th><th>Raw score</th><th>Blocking passes</th><th></th></tr>{}</table>", escape(&tenant), reviews.len(), rows),
    )
    .into_response()
}

async fn compare(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((tenant, review_id)): Path<(String, i64)>,
) -> Response {
    let Some(session) = session_from(&headers, &state) else {
        return Redirect::to("/login").into_response();
    };
    if !tenant_ok(&session, &tenant) {
        return (
            StatusCode::NOT_FOUND,
            page(
                "Not found",
                "<p>That record does not exist or is not visible to you.</p>",
            ),
        )
            .into_response();
    }
    let Some(detail) = review_detail(&state.db, &tenant, review_id)
        .await
        .ok()
        .flatten()
    else {
        return (
            StatusCode::NOT_FOUND,
            page(
                "Not found",
                "<p>That record does not exist or is not visible to you.</p>",
            ),
        )
            .into_response();
    };
    let mut body = format!(
        "<p>Raw score {:.3} (uncalibrated log-odds). Proposed by matcher: {}. Blocking passes: {}.</p>\
         <h2>Side-by-side comparison</h2><p>{}:{} vs {}:{}</p>\
         <h2>Field-level evidence</h2><pre>{}</pre>",
        detail["raw_score"].as_f64().unwrap_or(0.0),
        escape(detail["proposed_decision"].as_str().unwrap_or("")),
        escape(&detail["blocking_passes"].to_string()),
        escape(detail["left_source"].as_str().unwrap_or("")),
        escape(detail["left_external_id"].as_str().unwrap_or("")),
        escape(detail["right_source"].as_str().unwrap_or("")),
        escape(detail["right_external_id"].as_str().unwrap_or("")),
        escape(&detail["per_field_contributions"].to_string()),
    );
    if detail["state"] == "open" && session.role == "reviewer" {
        body.push_str(&format!(
            "<h2>Decide</h2>\
             <form method=\"post\" action=\"/t/{tenant}/reviews/{review_id}/accept\">\
             <input type=\"hidden\" name=\"csrf\" value=\"{}\">\
             <label>Rationale <input name=\"reason\"></label>\
             <label><input type=\"checkbox\" name=\"confirm\" value=\"yes\"> Confirm</label>\
             <button>Accept and merge</button></form>\
             <form method=\"post\" action=\"/t/{tenant}/reviews/{review_id}/reject\">\
             <input type=\"hidden\" name=\"csrf\" value=\"{}\">\
             <label>Rationale <input name=\"reason\"></label>\
             <label><input type=\"checkbox\" name=\"confirm\" value=\"yes\"> Confirm</label>\
             <button>Reject as distinct</button></form>",
            escape(&session.csrf),
            escape(&session.csrf)
        ));
    } else if session.role != "reviewer" {
        body.push_str("<p>Your role is viewer: you can inspect but not decide.</p>");
    }
    page(&format!("Review {review_id} ({tenant})"), &body).into_response()
}

#[derive(Deserialize)]
struct DecisionForm {
    csrf: Option<String>,
    confirm: Option<String>,
    reason: Option<String>,
}

async fn decide(
    state: AppState,
    headers: HeaderMap,
    tenant: String,
    review_id: i64,
    form: DecisionForm,
    accept: bool,
) -> Response {
    let Some(session) = session_from(&headers, &state) else {
        return Redirect::to("/login").into_response();
    };
    if !tenant_ok(&session, &tenant) {
        return StatusCode::NOT_FOUND.into_response();
    }
    if session.role != "reviewer" {
        return StatusCode::FORBIDDEN.into_response();
    }
    if form.csrf.as_deref() != Some(session.csrf.as_str()) {
        return StatusCode::FORBIDDEN.into_response();
    }
    if form.confirm.as_deref() != Some("yes")
        || form.reason.as_deref().unwrap_or("").trim().is_empty()
    {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let reason = form.reason.unwrap();
    let result = if accept {
        review_merge(&state.db, &tenant, review_id, &session.actor, &reason)
            .await
            .map(|_| ())
    } else {
        resolve_distinct(&state.db, &tenant, review_id, &session.actor, &reason).await
    };
    match result {
        Ok(()) => Redirect::to(&format!("/t/{tenant}/reviews/{review_id}")).into_response(),
        Err(_) => StatusCode::BAD_REQUEST.into_response(),
    }
}

async fn accept(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((tenant, review_id)): Path<(String, i64)>,
    Form(form): Form<DecisionForm>,
) -> Response {
    decide(state, headers, tenant, review_id, form, true).await
}

async fn reject(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((tenant, review_id)): Path<(String, i64)>,
    Form(form): Form<DecisionForm>,
) -> Response {
    decide(state, headers, tenant, review_id, form, false).await
}

async fn decisions(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(tenant): Path<String>,
) -> Response {
    let Some(session) = session_from(&headers, &state) else {
        return Redirect::to("/login").into_response();
    };
    if !tenant_ok(&session, &tenant) {
        return StatusCode::NOT_FOUND.into_response();
    }
    page(
        &format!("Decision log: {tenant}"),
        "<p>Append-only decision history.</p>",
    )
    .into_response()
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/login", get(login_get).post(login_post))
        .route("/", get(home))
        .route("/t/{tenant}/reviews", get(queue))
        .route("/t/{tenant}/reviews/{review_id}", get(compare))
        .route("/t/{tenant}/reviews/{review_id}/accept", post(accept))
        .route("/t/{tenant}/reviews/{review_id}/reject", post(reject))
        .route("/t/{tenant}/decisions", get(decisions))
        .with_state(state)
}

pub async fn serve(state: AppState, host: &str, port: u16) -> Result<(), String> {
    let listener = tokio::net::TcpListener::bind((host, port))
        .await
        .map_err(|e| e.to_string())?;
    axum::serve(listener, router(state))
        .await
        .map_err(|e| e.to_string())
}
