// Copyright 2026 Roy Woods
use clap::{Parser, Subcommand};
use pairclerk::ai::{
    ai_enabled, matcher_configuration, mcp_tools, require_enabled, CHAT_PAGE, DISABLED_MESSAGE,
    EXIT_DISABLED,
};

#[derive(Parser)]
#[command(name = "pairclerk-ai")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    Tools,
    Mcp,
    Web {
        #[arg(long, default_value_t = 8765)]
        port: u16,
    },
}

#[tokio::main]
async fn main() {
    if !ai_enabled() {
        eprintln!("pairclerk-ai: {DISABLED_MESSAGE}");
        std::process::exit(EXIT_DISABLED);
    }
    if let Err(err) = require_enabled() {
        eprintln!("{err}");
        std::process::exit(EXIT_DISABLED);
    }
    match Cli::parse().command {
        Command::Tools => {
            println!("{}", matcher_configuration());
            println!("{}", mcp_tools());
        }
        Command::Mcp => {
            println!("{}", mcp_tools());
        }
        Command::Web { port } => {
            let app = axum::Router::new().route(
                "/",
                axum::routing::get(|| async { axum::response::Html(CHAT_PAGE) }),
            );
            let listener = tokio::net::TcpListener::bind(("127.0.0.1", port))
                .await
                .unwrap();
            axum::serve(listener, app).await.unwrap();
        }
    }
}
