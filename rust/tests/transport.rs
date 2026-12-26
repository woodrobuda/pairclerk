// Copyright 2026 Roy Woods
use pairclerk::transport::plan_connection;

#[test]
fn weak_tcp_urls_are_rejected_before_a_socket() {
    let samples = [
        "postgresql+psycopg://role:secret@127.0.0.1:5432/pairclerk_test?sslmode=disable",
        "postgresql+psycopg://role:secret@localhost:5432/pairclerk_test?sslmode=require&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@localhost:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.2&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@localhost,127.0.0.1:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@127.0.0.1:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem&pairclerk_transport=insecure-loopback",
    ];
    let mut codes = Vec::new();
    for sample in samples {
        let err = plan_connection(sample).unwrap_err();
        let blob = serde_json::to_string(&err.status).unwrap();
        assert!(!blob.contains("secret"));
        assert!(!blob.contains("sslrootcert"));
        assert!(!err.status.ready);
        assert!(err.status.blocked);
        codes.push(err.status.code);
    }
    assert!(codes.iter().any(|c| c == "sslmode_not_verify_full"));
    assert!(codes.iter().any(|c| c == "tls_min_version_required"));
    assert!(codes.iter().any(|c| c == "transport_multi_host_rejected"));
    assert!(codes.iter().any(|c| c == "transport_loopback_not_exempt"));
}

#[test]
fn sqlite_memory_is_the_in_process_test_path() {
    let plan = plan_connection("sqlite::memory:").unwrap();
    assert!(plan.sqlite);
}
