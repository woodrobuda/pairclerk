// Copyright 2026 Roy Woods
use clap::{Parser, Subcommand};
use pairclerk::evaluate::write_baseline;
use pairclerk::repository::{
    connect, migrate, open_reviews, resolve_distinct, review_merge, validate_runtime_configuration,
};
use pairclerk::review_console::{load_reviewers, new_user_entry, ROLES};
use pairclerk::transport::plan_connection;
use pairclerk::web::{serve, AppState};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

#[derive(Parser)]
#[command(
    name = "pairclerk",
    about = "Private synthetic record-linkage experiment. Not a clinical MPI."
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    Evaluate {
        #[arg(long, default_value = "docs/evaluation.json")]
        output: PathBuf,
    },
    TransportCheck {
        #[arg(long)]
        database_url: Option<String>,
        #[arg(long)]
        database_url_file: Option<PathBuf>,
    },
    Migrate {
        #[arg(long)]
        database_url: Option<String>,
        #[arg(long)]
        database_url_file: Option<PathBuf>,
    },
    Reviews {
        tenant: String,
    },
    Reject {
        tenant: String,
        review_id: i64,
        #[arg(long)]
        reviewer: String,
        #[arg(long)]
        rationale: String,
    },
    Accept {
        tenant: String,
        review_id: i64,
        #[arg(long)]
        reviewer: String,
        #[arg(long)]
        rationale: String,
    },
    Ui {
        #[arg(long, default_value = "127.0.0.1")]
        host: String,
        #[arg(long, default_value_t = 8093)]
        port: u16,
    },
    UiUser {
        #[arg(long)]
        actor: String,
        #[arg(long, default_value = "viewer")]
        role: String,
        #[arg(long)]
        tenant: Vec<String>,
    },
}

fn read_url(direct: Option<String>, file: Option<PathBuf>) -> Result<String, String> {
    if direct.is_some() && file.is_some() {
        return Err("Pass only one of --database-url or --database-url-file.".into());
    }
    if let Some(path) = file {
        return std::fs::read_to_string(path)
            .map(|s| s.trim().to_string())
            .map_err(|e| e.to_string());
    }
    Ok(direct
        .or_else(|| std::env::var("PAIRCLERK_DATABASE_URL").ok())
        .unwrap_or_default())
}

#[tokio::main]
async fn main() {
    let cli = Cli::parse();
    if let Err(err) = validate_runtime_configuration() {
        eprintln!("{err}");
        std::process::exit(1);
    }
    match cli.command {
        Command::Evaluate { output } => match write_baseline(&output) {
            Ok(result) => println!("{}", serde_json::to_string_pretty(&result).unwrap()),
            Err(err) => {
                eprintln!("{err}");
                std::process::exit(1);
            }
        },
        Command::TransportCheck {
            database_url,
            database_url_file,
        } => {
            let url = read_url(database_url, database_url_file).unwrap_or_default();
            match plan_connection(&url) {
                Ok(_) => println!(
                    "{}",
                    serde_json::json!({"ready": true, "automatic_linking": false})
                ),
                Err(err) => {
                    eprintln!("{}", serde_json::to_string(&err.status).unwrap());
                    std::process::exit(2);
                }
            }
        }
        Command::Migrate {
            database_url,
            database_url_file,
        } => {
            let url = read_url(database_url, database_url_file).unwrap();
            let db = connect(&url).await.expect("connect");
            println!("{:?}", migrate(&db).await.expect("migrate"));
        }
        Command::Reviews { tenant } => {
            let url = std::env::var("PAIRCLERK_DATABASE_URL").expect("PAIRCLERK_DATABASE_URL");
            let db = connect(&url).await.expect("connect");
            println!(
                "{}",
                serde_json::to_string(&open_reviews(&db, &tenant).await.unwrap()).unwrap()
            );
        }
        Command::Reject {
            tenant,
            review_id,
            reviewer,
            rationale,
        } => {
            let url = std::env::var("PAIRCLERK_DATABASE_URL").expect("PAIRCLERK_DATABASE_URL");
            let db = connect(&url).await.expect("connect");
            resolve_distinct(&db, &tenant, review_id, &reviewer, &rationale)
                .await
                .expect("reject");
        }
        Command::Accept {
            tenant,
            review_id,
            reviewer,
            rationale,
        } => {
            let url = std::env::var("PAIRCLERK_DATABASE_URL").expect("PAIRCLERK_DATABASE_URL");
            let db = connect(&url).await.expect("connect");
            review_merge(&db, &tenant, review_id, &reviewer, &rationale)
                .await
                .expect("accept");
        }
        Command::Ui { host, port } => {
            let url = std::env::var("PAIRCLERK_DATABASE_URL").expect("PAIRCLERK_DATABASE_URL");
            let db = connect(&url).await.expect("connect");
            let spec = std::env::var("PAIRCLERK_UI_USERS").unwrap_or_default();
            let reviewers = load_reviewers(&spec).expect("reviewers");
            if reviewers.is_empty() {
                eprintln!("No reviewers configured");
                std::process::exit(1);
            }
            serve(
                AppState {
                    db,
                    reviewers,
                    sessions: Arc::new(Mutex::new(HashMap::new())),
                },
                &host,
                port,
            )
            .await
            .expect("ui");
        }
        Command::UiUser {
            actor,
            role,
            tenant,
        } => {
            if !ROLES.contains(&role.as_str()) {
                eprintln!("role must be viewer or reviewer");
                std::process::exit(1);
            }
            let (token, entry) = new_user_entry(&actor, &role, &tenant).expect("entry");
            println!(
                "{}",
                serde_json::json!({"token_shown_once": token, "PAIRCLERK_UI_USERS_entry": entry})
            );
        }
    }
}
