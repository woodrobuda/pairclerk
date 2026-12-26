// Copyright 2026 Roy Woods
use pairclerk::evaluate::run;
use std::env;
use std::path::PathBuf;
use std::process::Command;

fn python_run() -> serde_json::Value {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
    let python = root.join(".venv/bin/python");
    let python = if python.exists() {
        python
    } else {
        PathBuf::from("python3")
    };
    let output = Command::new(python)
        .current_dir(&root)
        .args([
            "-c",
            "import json; from pairclerk.evaluate import run; print(json.dumps(run(train_seed=71234, eval_seed=842021, households=120, train_households=240, link_threshold=9.0, review_threshold=0.0), sort_keys=True))",
        ])
        .output()
        .expect("python reference");
    if !output.status.success() {
        panic!(
            "python reference failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );
    }
    serde_json::from_slice(&output.stdout).expect("python json")
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-9
}

fn main() {
    let check = env::args().any(|a| a == "--check");
    let rust = run(71234, 842021, 120, 240, 9.0, 0.0).expect("rust evaluation");
    let python = python_run();
    let mut gaps = Vec::new();
    let rust_counts = &rust["evaluation"]["counts"];
    let py_counts = &python["evaluation"]["counts"];
    for key in [
        "gold_true_pairs",
        "gold_false_pairs",
        "true_link_and_review_candidates",
        "false_link_and_review_candidates",
        "false_splits",
        "false_review_candidates",
        "false_link_candidates_if_enabled",
        "link_candidates_not_linked",
        "review_candidates",
        "records",
        "candidate_pairs_total",
        "labeled_candidate_pairs",
        "evaluated_labeled_pairs_including_non_blocked",
        "automatic_merges_executed",
    ] {
        if rust_counts[key] != py_counts[key] {
            gaps.push(format!(
                "{key}: rust={} python={}",
                rust_counts[key], py_counts[key]
            ));
        }
    }
    for key in [
        "blocking_recall",
        "precision_link_and_review",
        "recall_link_and_review",
    ] {
        let r = rust["evaluation"]["metrics"][key]
            .as_f64()
            .unwrap_or(f64::NAN);
        let p = python["evaluation"]["metrics"][key]
            .as_f64()
            .unwrap_or(f64::NAN);
        if !close(r, p) {
            gaps.push(format!("{key}: rust={r} python={p}"));
        }
    }
    let report = serde_json::json!({
        "gap": gaps.len(),
        "fail": gaps.len(),
        "gaps": gaps,
        "automatic_linking": false,
        "legacy_fixtures_used": false,
    });
    println!("{}", serde_json::to_string_pretty(&report).unwrap());
    if check && !gaps.is_empty() {
        std::process::exit(1);
    }
}
