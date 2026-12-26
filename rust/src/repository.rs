// Copyright 2026 Roy Woods
use crate::config::{ALGORITHM_VERSION, NORMALIZATION_VERSION};
use crate::crypto::{associated_data, encrypt_identifier, equality_index, load_identifier_keys};
use crate::evidence_policy::public_diagnostics;
use crate::models::{MatchResult, Person};
use crate::normalize::{normalize, observed_names};
use crate::transport::{plan_connection, rustls_tls13_config, TransportSecurityError};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use sqlx::postgres::{PgConnectOptions, PgPoolOptions, PgSslMode};
use sqlx::{PgPool, Row, SqlitePool};
use std::path::PathBuf;
use uuid::Uuid;

#[derive(Clone)]
pub enum Database {
    Postgres(PgPool),
    Sqlite(SqlitePool),
}

pub fn validate_runtime_configuration() -> Result<(), String> {
    if std::env::var("PAIRCLERK_EVIDENCE_TABLE_REGISTRY")
        .ok()
        .map(|v| v.trim().is_empty())
        .unwrap_or(false)
        && std::env::var_os("PAIRCLERK_EVIDENCE_TABLE_REGISTRY").is_some()
    {
        return Err("Blank evidence table registry is not valid configuration".into());
    }
    for name in ["PAIRCLERK_API_KEY", "PAIRCLERK_PROVIDER_API_KEY"] {
        if let Ok(value) = std::env::var(name) {
            if value.trim().is_empty() {
                return Err(format!("{name} must not be blank or whitespace"));
            }
        }
    }
    if let Ok(automatic) = std::env::var("PAIRCLERK_AUTOMATIC_LINKING") {
        if !matches!(
            automatic.trim().to_lowercase().as_str(),
            "" | "0" | "false" | "no" | "off"
        ) {
            return Err(
                "Automatic linking is disabled and cannot be enabled by configuration".into(),
            );
        }
    }
    if let Ok(provider) = std::env::var("PAIRCLERK_ADVISORY_PROVIDER") {
        if !provider.trim().is_empty() {
            return Err("AI advisory providers are disabled".into());
        }
    }
    if let Ok(advisory) = std::env::var("PAIRCLERK_ADVISORY_ENABLED") {
        if !matches!(
            advisory.trim().to_lowercase().as_str(),
            "" | "0" | "false" | "no" | "off"
        ) {
            return Err("AI advisory is disabled and cannot be enabled by configuration".into());
        }
    }
    Ok(())
}

pub async fn connect(url: &str) -> Result<Database, String> {
    let plan = plan_connection(url).map_err(|e: TransportSecurityError| e.status.summary)?;
    if plan.sqlite {
        let pool = SqlitePool::connect(url).await.map_err(|e| e.to_string())?;
        return Ok(Database::Sqlite(pool));
    }
    if plan.kind == "tcp" {
        let _ = rustls_tls13_config(plan.sslrootcert.as_deref().unwrap_or(""))?;
    }
    let mut options = PgConnectOptions::new()
        .host(&plan.host)
        .username(&plan.user)
        .database(&plan.database);
    if let Some(port) = plan.port {
        options = options.port(port);
    }
    if let Some(password) = &plan.password {
        options = options.password(password);
    }
    if plan.kind == "tcp" {
        options = options
            .ssl_mode(PgSslMode::VerifyFull)
            .ssl_root_cert(plan.sslrootcert.as_deref().unwrap());
    } else {
        options = options.ssl_mode(PgSslMode::Disable);
    }
    let pool = PgPoolOptions::new()
        .max_connections(5)
        .connect_with(options)
        .await
        .map_err(|e| format!("database connection failed: {e}"))?;
    if plan.kind == "tcp" {
        let row = sqlx::query("SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
            .fetch_one(&pool)
            .await
            .map_err(|e| e.to_string())?;
        let ssl: bool = row.try_get("ssl").unwrap_or(false);
        let version: Option<String> = row.try_get("version").ok();
        if !ssl || version.as_deref() != Some("TLSv1.3") {
            return Err("TCP connection did not negotiate TLS 1.3".into());
        }
    }
    Ok(Database::Postgres(pool))
}

fn migrations_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("migrations")
}

pub async fn migrate(db: &Database) -> Result<Vec<String>, String> {
    match db {
        Database::Sqlite(pool) => {
            sqlite_schema(pool).await?;
            Ok(vec!["sqlite-memory".into()])
        }
        Database::Postgres(pool) => {
            sqlx::query("SELECT pg_advisory_xact_lock(718395206)")
                .execute(pool)
                .await
                .ok();
            sqlx::query(
                "CREATE TABLE IF NOT EXISTS schema_migration (name TEXT PRIMARY KEY, sha256 TEXT NOT NULL)",
            )
            .execute(pool)
            .await
            .map_err(|e| e.to_string())?;
            let mut applied = Vec::new();
            let mut paths: Vec<_> = std::fs::read_dir(migrations_dir())
                .map_err(|e| e.to_string())?
                .filter_map(|e| e.ok())
                .map(|e| e.path())
                .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("sql"))
                .collect();
            paths.sort();
            for path in paths {
                let name = path.file_name().unwrap().to_string_lossy().to_string();
                let bytes = std::fs::read(&path).map_err(|e| e.to_string())?;
                let digest = hex::encode(Sha256::digest(&bytes));
                let existing: Option<String> =
                    sqlx::query_scalar("SELECT sha256 FROM schema_migration WHERE name=$1")
                        .bind(&name)
                        .fetch_optional(pool)
                        .await
                        .map_err(|e| e.to_string())?;
                if let Some(existing) = existing {
                    if existing != digest {
                        return Err("Migration content changed; add a forward migration.".into());
                    }
                    continue;
                }
                let sql = String::from_utf8(bytes).map_err(|e| e.to_string())?;
                sqlx::raw_sql(sqlx::AssertSqlSafe(sql.as_str()))
                    .execute(pool)
                    .await
                    .map_err(|e| e.to_string())?;
                sqlx::query("INSERT INTO schema_migration(name, sha256) VALUES ($1,$2)")
                    .bind(&name)
                    .bind(&digest)
                    .execute(pool)
                    .await
                    .map_err(|e| e.to_string())?;
                applied.push(name);
            }
            Ok(applied)
        }
    }
}

async fn sqlite_schema(pool: &SqlitePool) -> Result<(), String> {
    sqlx::raw_sql(
        r#"
        CREATE TABLE IF NOT EXISTS identity_cluster (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'active', version INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS person_record (
            tenant TEXT NOT NULL, source TEXT NOT NULL, external_id TEXT NOT NULL,
            cluster_id INTEGER NOT NULL, current_version INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant, source, external_id)
        );
        CREATE TABLE IF NOT EXISTS person_version (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, source TEXT NOT NULL,
            external_id TEXT NOT NULL, version INTEGER NOT NULL,
            raw_payload TEXT NOT NULL, normalized_payload TEXT NOT NULL,
            normalization_version TEXT NOT NULL, raw_digest TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cluster_membership (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, cluster_id INTEGER NOT NULL,
            source TEXT NOT NULL, external_id TEXT NOT NULL, effective INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS match_run (
            id TEXT PRIMARY KEY, tenant TEXT NOT NULL, algorithm_version TEXT NOT NULL,
            candidate_count INTEGER NOT NULL, auto_linked_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS candidate_pair (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, tenant TEXT NOT NULL,
            left_external_id TEXT NOT NULL, right_external_id TEXT NOT NULL,
            left_source TEXT NOT NULL, right_source TEXT NOT NULL,
            blocking_passes TEXT NOT NULL, raw_score REAL NOT NULL,
            per_field_contributions TEXT NOT NULL, proposed_decision TEXT NOT NULL,
            automatic_linking_enabled INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS review_task (
            id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id INTEGER UNIQUE NOT NULL,
            tenant TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open',
            reviewer TEXT, rationale TEXT, expires_at TEXT
        );
        CREATE TABLE IF NOT EXISTS merge_edge (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL,
            source_cluster_id INTEGER NOT NULL, destination_cluster_id INTEGER NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS decision (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, review_id INTEGER,
            merge_edge_id INTEGER, type TEXT NOT NULL, actor TEXT NOT NULL, rationale TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS identifier_protection (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, source TEXT NOT NULL,
            external_id TEXT NOT NULL, purpose TEXT NOT NULL, nonce TEXT NOT NULL, ciphertext TEXT NOT NULL
        );
        "#,
    )
    .execute(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(())
}

fn normalized_payload(person: &crate::models::NormalizedPerson, equality: Option<&str>) -> Value {
    json!({
        "given_name": person.given_name,
        "family_name": person.family_name,
        "date_of_birth": person.date_of_birth.map(|d| d.to_string()),
        "sex": person.sex,
        "house_number": person.house_number,
        "street_key": person.street_key,
        "unit": person.unit,
        "city": person.city,
        "postal_code": person.postal_code,
        "identifier": Value::Null,
        "identifier_equality_index": equality,
        "identifier_quality": person.identifier_assessment.as_ref().map(|a| a.public_dict()),
        "nysiis_name": person.nysiis_name,
    })
}

pub async fn ingest_person(db: &Database, person: &Person) -> Result<i64, String> {
    let keys = load_identifier_keys()?;
    let normalized = normalize(person);
    let mut redacted = serde_json::to_value(person).unwrap();
    redacted["identifier"] = Value::Null;
    redacted["identifier_protection"] = json!(if person.identifier.is_some() {
        "aes-gcm"
    } else {
        "absent"
    });
    let digest = hex::encode(Sha256::digest(serde_json::to_vec(&redacted).unwrap()));
    match db {
        Database::Sqlite(pool) => {
            let cluster: i64 =
                sqlx::query_scalar("INSERT INTO identity_cluster(tenant) VALUES (?) RETURNING id")
                    .bind(&person.tenant)
                    .fetch_one(pool)
                    .await
                    .map_err(|e| e.to_string())?;
            sqlx::query(
                "INSERT INTO person_record(tenant,source,external_id,cluster_id) VALUES (?,?,?,?)",
            )
            .bind(&person.tenant)
            .bind(&person.source)
            .bind(&person.record_id)
            .bind(cluster)
            .execute(pool)
            .await
            .map_err(|e| e.to_string())?;
            let mut equality = None;
            if let (Some(identifier), Some(assessment)) =
                (&person.identifier, &normalized.identifier_assessment)
            {
                if assessment.block_exact {
                    if let Some(key) = &assessment.normalized_key {
                        equality = Some(equality_index(
                            key,
                            &keys.hmac_key,
                            &format!(
                                "{}|{}|{}",
                                person.tenant, assessment.scope_label, assessment.value_form
                            ),
                        )?);
                    }
                }
                let aad = associated_data(
                    &person.tenant,
                    &person.source,
                    &person.record_id,
                    "raw_identifier",
                    &assessment.type_code,
                    &assessment.value_form,
                );
                let (nonce, ciphertext) =
                    encrypt_identifier(identifier, &keys.encryption_key, &aad)?;
                sqlx::query("INSERT INTO identifier_protection(tenant,source,external_id,purpose,nonce,ciphertext) VALUES (?,?,?,?,?,?)")
                    .bind(&person.tenant).bind(&person.source).bind(&person.record_id)
                    .bind("raw_identifier").bind(nonce).bind(ciphertext)
                    .execute(pool).await.map_err(|e| e.to_string())?;
            }
            let payload = normalized_payload(&normalized, equality.as_deref());
            sqlx::query("INSERT INTO person_version(tenant,source,external_id,version,raw_payload,normalized_payload,normalization_version,raw_digest) VALUES (?,?,?,?,?,?,?,?)")
                .bind(&person.tenant).bind(&person.source).bind(&person.record_id).bind(1)
                .bind(redacted.to_string()).bind(payload.to_string())
                .bind(NORMALIZATION_VERSION).bind(digest)
                .execute(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("INSERT INTO cluster_membership(tenant,cluster_id,source,external_id) VALUES (?,?,?,?)")
                .bind(&person.tenant).bind(cluster).bind(&person.source).bind(&person.record_id)
                .execute(pool).await.map_err(|e| e.to_string())?;
            Ok(cluster)
        }
        Database::Postgres(pool) => {
            let cluster: i64 =
                sqlx::query_scalar("INSERT INTO identity_cluster(tenant) VALUES ($1) RETURNING id")
                    .bind(&person.tenant)
                    .fetch_one(pool)
                    .await
                    .map_err(|e| e.to_string())?;
            sqlx::query("INSERT INTO person_record(tenant,source,external_id,cluster_id) VALUES ($1,$2,$3,$4)")
                .bind(&person.tenant).bind(&person.source).bind(&person.record_id).bind(cluster)
                .execute(pool).await.map_err(|e| e.to_string())?;
            let mut equality = None;
            if let (Some(identifier), Some(assessment)) =
                (&person.identifier, &normalized.identifier_assessment)
            {
                if assessment.block_exact {
                    if let Some(key) = &assessment.normalized_key {
                        equality = Some(equality_index(
                            key,
                            &keys.hmac_key,
                            &format!(
                                "{}|{}|{}",
                                person.tenant, assessment.scope_label, assessment.value_form
                            ),
                        )?);
                    }
                }
                let aad = associated_data(
                    &person.tenant,
                    &person.source,
                    &person.record_id,
                    "raw_identifier",
                    &assessment.type_code,
                    &assessment.value_form,
                );
                let (nonce, ciphertext) =
                    encrypt_identifier(identifier, &keys.encryption_key, &aad)?;
                sqlx::query("INSERT INTO identifier_protection(tenant,source,external_id,version,purpose,alg,key_id,nonce,ciphertext,aad_scope,equality_index,type_code,value_form,quality_state) VALUES ($1,$2,$3,1,$4,'AES-256-GCM',$5,$6,$7,$8,$9,$10,$11,$12)")
                    .bind(&person.tenant).bind(&person.source).bind(&person.record_id)
                    .bind("raw_identifier").bind(&keys.key_id).bind(nonce).bind(ciphertext)
                    .bind(String::from_utf8_lossy(&aad).to_string())
                    .bind(equality.clone())
                    .bind(&assessment.type_code).bind(&assessment.value_form).bind(&assessment.quality_state)
                    .execute(pool).await.map_err(|e| e.to_string())?;
            }
            let payload = normalized_payload(&normalized, equality.as_deref());
            sqlx::query("INSERT INTO person_version(tenant,source,external_id,version,raw_payload,normalized_payload,normalization_version,raw_digest) VALUES ($1,$2,$3,1,$4::jsonb,$5::jsonb,$6,$7)")
                .bind(&person.tenant).bind(&person.source).bind(&person.record_id)
                .bind(redacted.to_string()).bind(payload.to_string())
                .bind(NORMALIZATION_VERSION).bind(digest)
                .execute(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("INSERT INTO cluster_membership(tenant,cluster_id,source,external_id) VALUES ($1,$2,$3,$4)")
                .bind(&person.tenant).bind(cluster).bind(&person.source).bind(&person.record_id)
                .execute(pool).await.map_err(|e| e.to_string())?;
            let observation = &observed_names(person)[0];
            sqlx::query("INSERT INTO person_name_observation(tenant,source,external_id,sequence,use,family,given,text,provenance,source_digest) VALUES ($1,$2,$3,1,$4,$5,$6::jsonb,$7,$8,$9)")
                .bind(&person.tenant).bind(&person.source).bind(&person.record_id)
                .bind(&observation.use_).bind(&observation.family)
                .bind(serde_json::to_string(&observation.given).unwrap())
                .bind(&observation.text).bind(&observation.provenance)
                .bind(hex::encode(Sha256::digest(observation.text.as_bytes())))
                .execute(pool).await.map_err(|e| e.to_string())?;
            Ok(cluster)
        }
    }
}

pub fn evidence(result: &MatchResult) -> Value {
    json!({
        "raw_score": result.raw_score,
        "decision": result.decision,
        "algorithm_version": result.algorithm_version,
        "blocking_passes": result.blocking_passes,
        "automatic_linking_enabled": false,
        "score_scale": "uncalibrated_log_odds",
        "calibrated_probability": Value::Null,
        "diagnostics": public_diagnostics(result.diagnostics.as_ref()),
        "per_field_contributions": result.contributions,
    })
}

pub async fn persist_match_run(
    db: &Database,
    tenant: &str,
    results: &[MatchResult],
    candidate_count: usize,
    auto_linked_count: usize,
) -> Result<String, String> {
    if candidate_count != results.len() || auto_linked_count != 0 {
        return Err("Auto-linking is review-only in this baseline.".into());
    }
    let run_id = Uuid::new_v4().to_string();
    match db {
        Database::Sqlite(pool) => {
            sqlx::query("INSERT INTO match_run(id,tenant,algorithm_version,candidate_count,auto_linked_count) VALUES (?,?,?,?,0)")
                .bind(&run_id).bind(tenant).bind(ALGORITHM_VERSION).bind(candidate_count as i64)
                .execute(pool).await.map_err(|e| e.to_string())?;
            for result in results {
                let pair_id: i64 = sqlx::query_scalar("INSERT INTO candidate_pair(run_id,tenant,left_external_id,right_external_id,left_source,right_source,blocking_passes,raw_score,per_field_contributions,proposed_decision,automatic_linking_enabled) VALUES (?,?,?,?,?,?,?,?,?,?,0) RETURNING id")
                    .bind(&run_id).bind(tenant).bind(&result.left).bind(&result.right)
                    .bind(&result.left_source).bind(&result.right_source)
                    .bind(serde_json::to_string(&result.blocking_passes).unwrap())
                    .bind(result.raw_score)
                    .bind(serde_json::to_string(&result.contributions).unwrap())
                    .bind(&result.decision)
                    .fetch_one(pool).await.map_err(|e| e.to_string())?;
                if result.decision == "review" || result.decision == "link_candidate" {
                    sqlx::query("INSERT INTO review_task(tenant,candidate_id,expires_at) VALUES (?,?, datetime('now','+14 days'))")
                        .bind(tenant).bind(pair_id)
                        .execute(pool).await.map_err(|e| e.to_string())?;
                }
            }
        }
        Database::Postgres(pool) => {
            sqlx::query("INSERT INTO match_run(id,tenant,algorithm_version,normalization_version,configuration,candidate_count,auto_linked_count) VALUES ($1::uuid,$2,$3,$4,$5::jsonb,$6,0)")
                .bind(&run_id).bind(tenant).bind(ALGORITHM_VERSION).bind(NORMALIZATION_VERSION)
                .bind(json!({"automatic_linking": false, "source": "independent-experiment"}).to_string())
                .bind(candidate_count as i32)
                .execute(pool).await.map_err(|e| e.to_string())?;
            for result in results {
                let pair_id: i64 = sqlx::query_scalar("INSERT INTO candidate_pair(run_id,tenant,left_external_id,right_external_id,left_source,right_source,blocking_passes,raw_score,algorithm_version,per_field_contributions,proposed_decision,automatic_linking_enabled) VALUES ($1::uuid,$2,$3,$4,$5,$6,$7::jsonb,$8,$9,$10::jsonb,$11,FALSE) RETURNING id")
                    .bind(&run_id).bind(tenant).bind(&result.left).bind(&result.right)
                    .bind(&result.left_source).bind(&result.right_source)
                    .bind(serde_json::to_string(&result.blocking_passes).unwrap())
                    .bind(result.raw_score).bind(ALGORITHM_VERSION)
                    .bind(serde_json::to_string(&result.contributions).unwrap())
                    .bind(&result.decision)
                    .fetch_one(pool).await.map_err(|e| e.to_string())?;
                if result.decision == "review" || result.decision == "link_candidate" {
                    sqlx::query("INSERT INTO review_task(tenant,candidate_id,expires_at) VALUES ($1,$2, CURRENT_TIMESTAMP + INTERVAL '14 days')")
                        .bind(tenant).bind(pair_id)
                        .execute(pool).await.map_err(|e| e.to_string())?;
                }
            }
        }
    }
    Ok(run_id)
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct OpenReview {
    pub id: i64,
    pub left_external_id: String,
    pub right_external_id: String,
    pub raw_score: f64,
    pub blocking_passes: Vec<String>,
}

pub async fn open_reviews(db: &Database, tenant: &str) -> Result<Vec<OpenReview>, String> {
    match db {
        Database::Sqlite(pool) => {
            let rows = sqlx::query("SELECT r.id, c.left_external_id, c.right_external_id, c.raw_score, c.blocking_passes FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id WHERE r.tenant=? AND r.state='open' ORDER BY c.raw_score DESC")
                .bind(tenant).fetch_all(pool).await.map_err(|e| e.to_string())?;
            Ok(rows
                .into_iter()
                .map(|row| OpenReview {
                    id: row.get("id"),
                    left_external_id: row.get("left_external_id"),
                    right_external_id: row.get("right_external_id"),
                    raw_score: row.get("raw_score"),
                    blocking_passes: serde_json::from_str(&row.get::<String, _>("blocking_passes"))
                        .unwrap_or_default(),
                })
                .collect())
        }
        Database::Postgres(pool) => {
            let rows = sqlx::query("SELECT r.id, c.left_external_id, c.right_external_id, c.raw_score, c.blocking_passes FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id WHERE r.tenant=$1 AND r.state='open' AND r.expires_at > CURRENT_TIMESTAMP ORDER BY c.raw_score DESC")
                .bind(tenant).fetch_all(pool).await.map_err(|e| e.to_string())?;
            Ok(rows
                .into_iter()
                .map(|row| {
                    let passes: Value = row.try_get("blocking_passes").unwrap_or(json!([]));
                    OpenReview {
                        id: row.get("id"),
                        left_external_id: row.get("left_external_id"),
                        right_external_id: row.get("right_external_id"),
                        raw_score: row.get("raw_score"),
                        blocking_passes: serde_json::from_value(passes).unwrap_or_default(),
                    }
                })
                .collect())
        }
    }
}

pub async fn resolve_distinct(
    db: &Database,
    tenant: &str,
    review_id: i64,
    actor: &str,
    why: &str,
) -> Result<(), String> {
    match db {
        Database::Sqlite(pool) => {
            let updated = sqlx::query("UPDATE review_task SET state='distinct', reviewer=?, rationale=? WHERE tenant=? AND id=? AND state='open'")
                .bind(actor).bind(why).bind(tenant).bind(review_id)
                .execute(pool).await.map_err(|e| e.to_string())?.rows_affected();
            if updated != 1 {
                return Err("Review is absent, expired, resolved, or outside this tenant.".into());
            }
            sqlx::query("INSERT INTO decision(tenant,review_id,type,actor,rationale) VALUES (?,?, 'distinct', ?, ?)")
                .bind(tenant).bind(review_id).bind(actor).bind(why)
                .execute(pool).await.map_err(|e| e.to_string())?;
        }
        Database::Postgres(pool) => {
            let updated = sqlx::query("UPDATE review_task SET state='distinct', reviewer=$1, rationale=$2, resolved_at=CURRENT_TIMESTAMP WHERE tenant=$3 AND id=$4 AND state='open' AND expires_at>CURRENT_TIMESTAMP")
                .bind(actor).bind(why).bind(tenant).bind(review_id)
                .execute(pool).await.map_err(|e| e.to_string())?.rows_affected();
            if updated != 1 {
                return Err("Review is absent, expired, resolved, or outside this tenant.".into());
            }
            sqlx::query("INSERT INTO decision(tenant,review_id,type,actor,rationale) VALUES ($1,$2,'distinct',$3,$4)")
                .bind(tenant).bind(review_id).bind(actor).bind(why)
                .execute(pool).await.map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

pub async fn review_merge(
    db: &Database,
    tenant: &str,
    review_id: i64,
    actor: &str,
    why: &str,
) -> Result<i64, String> {
    match db {
        Database::Sqlite(pool) => {
            let row = sqlx::query("SELECT c.left_external_id, c.right_external_id, c.left_source, c.right_source FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id WHERE r.tenant=? AND r.id=? AND r.state='open'")
                .bind(tenant).bind(review_id)
                .fetch_optional(pool).await.map_err(|e| e.to_string())?
                .ok_or_else(|| "Review is absent, expired, resolved, or outside this tenant.".to_string())?;
            let left: String = row.get("left_external_id");
            let right: String = row.get("right_external_id");
            let left_source: String = row.get("left_source");
            let right_source: String = row.get("right_source");
            let left_cluster: i64 = sqlx::query_scalar("SELECT cluster_id FROM person_record WHERE tenant=? AND source=? AND external_id=?")
                .bind(tenant).bind(&left_source).bind(&left).fetch_one(pool).await.map_err(|e| e.to_string())?;
            let right_cluster: i64 = sqlx::query_scalar("SELECT cluster_id FROM person_record WHERE tenant=? AND source=? AND external_id=?")
                .bind(tenant).bind(&right_source).bind(&right).fetch_one(pool).await.map_err(|e| e.to_string())?;
            if left_cluster == right_cluster {
                return Err("The pair already shares a cluster.".into());
            }
            let members: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM cluster_membership WHERE tenant=? AND (cluster_id=? OR cluster_id=?) AND effective=1")
                .bind(tenant).bind(left_cluster).bind(right_cluster)
                .fetch_one(pool).await.map_err(|e| e.to_string())?;
            if members != 2 {
                return Err("Stale transitive evidence requires a fresh reviewed comparison of the current full cluster before merging".into());
            }
            sqlx::query("UPDATE review_task SET state='merged', reviewer=?, rationale=? WHERE tenant=? AND id=?")
                .bind(actor).bind(why).bind(tenant).bind(review_id)
                .execute(pool).await.map_err(|e| e.to_string())?;
            let edge: i64 = sqlx::query_scalar("INSERT INTO merge_edge(tenant,source_cluster_id,destination_cluster_id,actor,reason) VALUES (?,?,?,?,?) RETURNING id")
                .bind(tenant).bind(left_cluster).bind(right_cluster).bind(actor).bind(why)
                .fetch_one(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("UPDATE person_record SET cluster_id=? WHERE tenant=? AND cluster_id=?")
                .bind(right_cluster)
                .bind(tenant)
                .bind(left_cluster)
                .execute(pool)
                .await
                .map_err(|e| e.to_string())?;
            sqlx::query("UPDATE identity_cluster SET state='merged' WHERE tenant=? AND id=?")
                .bind(tenant)
                .bind(left_cluster)
                .execute(pool)
                .await
                .map_err(|e| e.to_string())?;
            sqlx::query("INSERT INTO decision(tenant,review_id,merge_edge_id,type,actor,rationale) VALUES (?,?,?,'link',?,?)")
                .bind(tenant).bind(review_id).bind(edge).bind(actor).bind(why)
                .execute(pool).await.map_err(|e| e.to_string())?;
            Ok(edge)
        }
        Database::Postgres(pool) => {
            let row = sqlx::query("SELECT c.left_external_id, c.right_external_id, c.left_source, c.right_source, c.id FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id WHERE r.tenant=$1 AND r.id=$2 AND r.state='open' AND c.proposed_decision IN ('link_candidate','review') AND r.expires_at>CURRENT_TIMESTAMP")
                .bind(tenant).bind(review_id)
                .fetch_optional(pool).await.map_err(|e| e.to_string())?
                .ok_or_else(|| "Review is absent, expired, resolved, or outside this tenant.".to_string())?;
            let left: String = row.get("left_external_id");
            let right: String = row.get("right_external_id");
            let left_source: String = row.get("left_source");
            let right_source: String = row.get("right_source");
            let candidate_id: i64 = row.get("id");
            let left_cluster: i64 = sqlx::query_scalar("SELECT cluster_id FROM person_record WHERE tenant=$1 AND source=$2 AND external_id=$3")
                .bind(tenant).bind(&left_source).bind(&left).fetch_one(pool).await.map_err(|e| e.to_string())?;
            let right_cluster: i64 = sqlx::query_scalar("SELECT cluster_id FROM person_record WHERE tenant=$1 AND source=$2 AND external_id=$3")
                .bind(tenant).bind(&right_source).bind(&right).fetch_one(pool).await.map_err(|e| e.to_string())?;
            if left_cluster == right_cluster {
                return Err("The pair already shares a cluster.".into());
            }
            let history: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM merge_edge WHERE tenant=$1 AND ((source_cluster_id=$2 OR destination_cluster_id=$2) OR (source_cluster_id=$3 OR destination_cluster_id=$3))")
                .bind(tenant).bind(left_cluster).bind(right_cluster)
                .fetch_one(pool).await.map_err(|e| e.to_string())?;
            let members: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM cluster_membership WHERE tenant=$1 AND (cluster_id=$2 OR cluster_id=$3) AND effective")
                .bind(tenant).bind(left_cluster).bind(right_cluster)
                .fetch_one(pool).await.map_err(|e| e.to_string())?;
            if history != 0 || members != 2 {
                return Err("Stale transitive evidence requires a fresh reviewed comparison of the current full cluster before merging".into());
            }
            sqlx::query("UPDATE review_task SET state='merged', reviewer=$1, rationale=$2, resolved_at=CURRENT_TIMESTAMP WHERE tenant=$3 AND id=$4 AND state='open'")
                .bind(actor).bind(why).bind(tenant).bind(review_id)
                .execute(pool).await.map_err(|e| e.to_string())?;
            let edge: i64 = sqlx::query_scalar("INSERT INTO merge_edge(tenant,source_cluster_id,destination_cluster_id,evidence_id,actor,reason,prior_source_version,prior_destination_version) VALUES ($1,$2,$3,$4,$5,$6,0,0) RETURNING id")
                .bind(tenant).bind(left_cluster).bind(right_cluster).bind(candidate_id).bind(actor).bind(why)
                .fetch_one(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("UPDATE cluster_membership SET effective=FALSE WHERE tenant=$1 AND cluster_id=$2 AND effective")
                .bind(tenant).bind(left_cluster).execute(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("UPDATE person_record SET cluster_id=$1, current_version=current_version+1 WHERE tenant=$2 AND cluster_id=$3")
                .bind(right_cluster).bind(tenant).bind(left_cluster)
                .execute(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("UPDATE identity_cluster SET state='merged', version=version+1 WHERE tenant=$1 AND id=$2")
                .bind(tenant).bind(left_cluster).execute(pool).await.map_err(|e| e.to_string())?;
            sqlx::query("UPDATE identity_cluster SET version=version+1 WHERE tenant=$1 AND id=$2")
                .bind(tenant)
                .bind(right_cluster)
                .execute(pool)
                .await
                .map_err(|e| e.to_string())?;
            sqlx::query("INSERT INTO decision(tenant,review_id,merge_edge_id,type,actor,rationale) VALUES ($1,$2,$3,'link',$4,$5)")
                .bind(tenant).bind(review_id).bind(edge).bind(actor).bind(why)
                .execute(pool).await.map_err(|e| e.to_string())?;
            Ok(edge)
        }
    }
}

pub async fn review_detail(
    db: &Database,
    tenant: &str,
    review_id: i64,
) -> Result<Option<Value>, String> {
    match db {
        Database::Sqlite(pool) => {
            let row = sqlx::query("SELECT r.id, r.state, c.left_source, c.left_external_id, c.right_source, c.right_external_id, c.raw_score, c.blocking_passes, c.per_field_contributions, c.proposed_decision FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id WHERE r.tenant=? AND r.id=?")
                .bind(tenant).bind(review_id)
                .fetch_optional(pool).await.map_err(|e| e.to_string())?;
            Ok(row.map(|row| json!({
                "id": row.get::<i64,_>("id"),
                "state": row.get::<String,_>("state"),
                "left_source": row.get::<String,_>("left_source"),
                "left_external_id": row.get::<String,_>("left_external_id"),
                "right_source": row.get::<String,_>("right_source"),
                "right_external_id": row.get::<String,_>("right_external_id"),
                "raw_score": row.get::<f64,_>("raw_score"),
                "blocking_passes": serde_json::from_str::<Value>(&row.get::<String,_>("blocking_passes")).unwrap_or(json!([])),
                "per_field_contributions": serde_json::from_str::<Value>(&row.get::<String,_>("per_field_contributions")).unwrap_or(json!([])),
                "proposed_decision": row.get::<String,_>("proposed_decision"),
            })))
        }
        Database::Postgres(pool) => {
            let row = sqlx::query("SELECT r.id, r.state, c.left_source, c.left_external_id, c.right_source, c.right_external_id, c.raw_score, c.blocking_passes, c.per_field_contributions, c.proposed_decision FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id AND c.tenant=r.tenant WHERE r.tenant=$1 AND r.id=$2")
                .bind(tenant).bind(review_id)
                .fetch_optional(pool).await.map_err(|e| e.to_string())?;
            Ok(row.map(|row| json!({
                "id": row.get::<i64,_>("id"),
                "state": row.get::<String,_>("state"),
                "left_source": row.get::<String,_>("left_source"),
                "left_external_id": row.get::<String,_>("left_external_id"),
                "right_source": row.get::<String,_>("right_source"),
                "right_external_id": row.get::<String,_>("right_external_id"),
                "raw_score": row.get::<f64,_>("raw_score"),
                "blocking_passes": row.try_get::<Value,_>("blocking_passes").unwrap_or(json!([])),
                "per_field_contributions": row.try_get::<Value,_>("per_field_contributions").unwrap_or(json!([])),
                "proposed_decision": row.get::<String,_>("proposed_decision"),
            })))
        }
    }
}
