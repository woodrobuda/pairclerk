// Copyright 2026 Roy Woods
//! TCP database connections require TLS 1.3 and certificate hostname verification.
//! Fail closed: weak URLs never open a socket.
use serde::Serialize;
use std::collections::BTreeSet;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use uuid::Uuid;

const ENV_OVERRIDES: &[&str] = &[
    "PGCHANNELBINDING",
    "PGHOST",
    "PGHOSTADDR",
    "PGREQUIRESSL",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGSSLCRL",
    "PGSSLCRLDIR",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLMAXPROTOCOLVERSION",
    "PGSSLMINPROTOCOLVERSION",
    "PGSSLMODE",
    "PGSSLNEGOTIATION",
    "PGSSLROOTCERT",
    "PGSYSCONFDIR",
];

#[derive(Clone, Debug, Serialize)]
pub struct TransportStatus {
    pub ready: bool,
    pub blocked: bool,
    pub severity: String,
    pub code: String,
    pub phase: String,
    pub summary: String,
    pub action: String,
    pub correlation_id: String,
    pub timestamp: String,
    pub transport: String,
    pub negotiated_protocol: Option<String>,
    pub automatic_linking: bool,
    pub gui_delivered: bool,
}

#[derive(Debug)]
pub struct TransportSecurityError {
    pub status: TransportStatus,
}

impl std::fmt::Display for TransportSecurityError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.status.summary)
    }
}
impl std::error::Error for TransportSecurityError {}

#[derive(Clone, Debug)]
pub struct ConnectionPlan {
    pub kind: String,
    pub host: String,
    pub port: Option<u16>,
    pub database: String,
    pub user: String,
    pub password: Option<String>,
    pub sslrootcert: Option<String>,
    pub transport: String,
    pub sqlite: bool,
}

fn now() -> String {
    chrono::Utc::now().to_rfc3339()
}

pub fn status(
    ready: bool,
    code: &str,
    phase: &str,
    summary: &str,
    action: &str,
    transport: &str,
    negotiated_protocol: Option<String>,
) -> TransportStatus {
    TransportStatus {
        ready,
        blocked: !ready,
        severity: if ready {
            "ready".into()
        } else {
            "action_required".into()
        },
        code: code.into(),
        phase: phase.into(),
        summary: summary.into(),
        action: action.into(),
        correlation_id: Uuid::new_v4().simple().to_string(),
        timestamp: now(),
        transport: transport.into(),
        negotiated_protocol,
        automatic_linking: false,
        gui_delivered: false,
    }
}

fn reject(status: TransportStatus) -> TransportSecurityError {
    TransportSecurityError { status }
}

fn ca_file_ok(path: &str) -> bool {
    let path = Path::new(path);
    if !path.is_absolute() {
        return false;
    }
    let Ok(meta) = std::fs::metadata(path) else {
        return false;
    };
    if !meta.is_file() {
        return false;
    }
    if meta.permissions().mode() & 0o002 != 0 {
        return false;
    }
    std::fs::File::open(path).is_ok()
}

fn socket_dir_ok(path: &str) -> bool {
    let path = Path::new(path);
    if !path.is_absolute() {
        return false;
    }
    let Ok(meta) = std::fs::metadata(path) else {
        return false;
    };
    meta.is_dir() && meta.permissions().mode() & 0o002 == 0
}

pub fn plan_connection(url: &str) -> Result<ConnectionPlan, TransportSecurityError> {
    if url.starts_with("sqlite:") {
        return Ok(ConnectionPlan {
            kind: "sqlite".into(),
            host: String::new(),
            port: None,
            database: url.trim_start_matches("sqlite:").into(),
            user: String::new(),
            password: None,
            sslrootcert: None,
            transport: "sqlite-memory".into(),
            sqlite: true,
        });
    }
    for name in ENV_OVERRIDES {
        if std::env::var(name)
            .map(|v| !v.trim().is_empty())
            .unwrap_or(false)
        {
            return Err(reject(status(
                false,
                "transport_env_override_rejected",
                "configuration",
                "Environment settings that can change the database host or TLS policy are set.",
                "Unset PostgreSQL host, service, and SSL environment variables. Put only the enforced TLS parameters in the database URL.",
                "unspecified",
                None,
            )));
        }
    }
    if !(url.starts_with("postgresql+psycopg://")
        || url.starts_with("postgresql://")
        || url.starts_with("postgres://"))
    {
        return Err(reject(status(
            false,
            "transport_unsupported_url",
            "configuration",
            "The database URL is not a supported PostgreSQL URL.",
            "Use a postgresql URL with the TLS parameters required for TCP, or the explicit Unix-socket development exception.",
            "unspecified",
            None,
        )));
    }
    let parsed = url::Url::parse(url).map_err(|_| {
        reject(status(
            false,
            "transport_url_unreadable",
            "configuration",
            "The database URL could not be read.",
            "Replace the database URL with a single postgresql URL.",
            "unspecified",
            None,
        ))
    })?;
    let mut query: Vec<(String, String)> = parsed
        .query_pairs()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    let keys: Vec<_> = query.iter().map(|(k, _)| k.clone()).collect();
    let unique: BTreeSet<_> = keys.iter().cloned().collect();
    if keys.len() != unique.len() {
        return Err(reject(status(
            false,
            "transport_conflicting_parameters",
            "configuration",
            "The database URL repeats a connection parameter.",
            "Specify each connection parameter once.",
            "unspecified",
            None,
        )));
    }
    let qmap: std::collections::BTreeMap<_, _> = query.drain(..).collect();
    let mut hosts = Vec::new();
    if let Some(host) = parsed.host_str() {
        hosts.push(host.to_string());
    }
    if let Some(query_host) = qmap.get("host") {
        if !hosts.iter().any(|h| h == query_host) {
            hosts.push(query_host.clone());
        }
    }
    if hosts.iter().any(|h| h.contains(',')) {
        return Err(reject(status(
            false,
            "transport_multi_host_rejected",
            "configuration",
            "Multiple database hosts are not supported.",
            "Use one database host. Configure failover outside this application.",
            "unspecified",
            None,
        )));
    }
    let socket_hosts: Vec<_> = hosts
        .iter()
        .filter(|h| h.starts_with('/'))
        .cloned()
        .collect();
    let tcp_hosts: Vec<_> = hosts
        .iter()
        .filter(|h| !h.starts_with('/'))
        .cloned()
        .collect();
    let exception = qmap.get("pairclerk_transport").cloned().unwrap_or_default();
    if !exception.is_empty() && exception != "unix-socket-dev" {
        let code = if exception.contains("loopback") || exception.contains("insecure") {
            "transport_loopback_not_exempt"
        } else {
            "unix_socket_exception_invalid"
        };
        return Err(reject(status(
            false,
            code,
            "configuration",
            "Loopback TCP is not exempt from TLS, and the socket exception value is not recognized.",
            "Use TLS 1.3 with verify-full for every TCP host, including loopback. The only socket value is unix-socket-dev.",
            if tcp_hosts.is_empty() { "unspecified" } else { "tcp" },
            None,
        )));
    }
    if !socket_hosts.is_empty() && !tcp_hosts.is_empty() {
        return Err(reject(status(
            false,
            "unix_socket_tcp_conflict",
            "configuration",
            "The database URL mixes a Unix socket with a TCP host.",
            "Choose either one TCP host with TLS 1.3 or the Unix-socket development exception.",
            "unspecified",
            None,
        )));
    }
    if socket_hosts.len() > 1 || tcp_hosts.len() > 1 {
        return Err(reject(status(
            false,
            "transport_multi_host_rejected",
            "configuration",
            "Multiple database hosts are not supported.",
            "Use one database host.",
            "unspecified",
            None,
        )));
    }
    if exception == "unix-socket-dev" {
        let socket_dir = socket_hosts.first().cloned().unwrap_or_default();
        let allowed: BTreeSet<&str> = ["host", "port", "pairclerk_transport", "connect_timeout"]
            .into_iter()
            .collect();
        if qmap.keys().any(|k| !allowed.contains(k.as_str())) || socket_dir.is_empty() {
            return Err(reject(status(
                false,
                "unix_socket_exception_invalid",
                "configuration",
                "The Unix-socket development exception is incomplete or has extra parameters.",
                "Use only the socket directory, pairclerk_transport=unix-socket-dev, and an optional connect_timeout.",
                "unix-socket",
                None,
            )));
        }
        if !socket_dir_ok(&socket_dir) {
            return Err(reject(status(
                false,
                "unix_socket_permissions_rejected",
                "configuration",
                "The Unix socket directory is missing or world-writable.",
                "Point the development exception at an absolute socket directory that is not world-writable.",
                "unix-socket",
                None,
            )));
        }
        let database = parsed.path().trim_start_matches('/').to_string();
        let user = parsed.username().to_string();
        if database.is_empty() || user.is_empty() {
            return Err(reject(status(
                false,
                "transport_unsupported_url",
                "configuration",
                "The database URL is missing the database name or user.",
                "Include the database name and user. Do not rely on environment defaults.",
                "unix-socket",
                None,
            )));
        }
        return Ok(ConnectionPlan {
            kind: "unix".into(),
            host: socket_dir,
            port: qmap.get("port").and_then(|p| p.parse().ok()),
            database,
            user,
            password: parsed.password().map(|p| p.to_string()),
            sslrootcert: None,
            transport: "unix-socket".into(),
            sqlite: false,
        });
    }
    if !socket_hosts.is_empty() {
        return Err(reject(status(
            false,
            "unix_socket_exception_required",
            "configuration",
            "A Unix socket requires the explicit development exception.",
            "Add pairclerk_transport=unix-socket-dev only for a local development socket, or use TCP with TLS 1.3.",
            "unix-socket",
            None,
        )));
    }
    if tcp_hosts.is_empty() {
        return Err(reject(status(
            false,
            "transport_unsupported_url",
            "configuration",
            "The database URL does not name one TCP host or one Unix socket.",
            "Set one TCP host and the TLS 1.3 parameters, or use the Unix-socket development exception.",
            "unspecified",
            None,
        )));
    }
    let allowed: BTreeSet<&str> = [
        "sslmode",
        "ssl_min_protocol_version",
        "ssl_max_protocol_version",
        "sslrootcert",
        "connect_timeout",
    ]
    .into_iter()
    .collect();
    if qmap.keys().any(|k| !allowed.contains(k.as_str())) {
        return Err(reject(status(
            false,
            "transport_unsupported_parameter",
            "configuration",
            "The database URL contains a parameter this application does not accept.",
            "Remove hostaddr, service, options, and every SSL parameter other than sslmode, ssl_min_protocol_version, sslrootcert, and optional ssl_max_protocol_version.",
            "tcp",
            None,
        )));
    }
    if qmap.get("sslmode").map(String::as_str) != Some("verify-full") {
        return Err(reject(status(
            false,
            "sslmode_not_verify_full",
            "configuration",
            "TCP database connections must authenticate the server certificate and hostname.",
            "Set sslmode=verify-full. Do not use disable, allow, prefer, require, or verify-ca.",
            "tcp",
            None,
        )));
    }
    if qmap.get("ssl_min_protocol_version").map(String::as_str) != Some("TLSv1.3") {
        return Err(reject(status(
            false,
            "tls_min_version_required",
            "configuration",
            "TCP database connections must set TLS 1.3 as the minimum protocol.",
            "Set ssl_min_protocol_version=TLSv1.3. There is no TLS 1.2 exception.",
            "tcp",
            None,
        )));
    }
    if let Some(max) = qmap.get("ssl_max_protocol_version") {
        if max != "TLSv1.3" {
            return Err(reject(status(
                false,
                "tls_max_version_conflict",
                "configuration",
                "The maximum TLS version conflicts with the TLS 1.3 minimum.",
                "Omit ssl_max_protocol_version or set it to TLSv1.3.",
                "tcp",
                None,
            )));
        }
    }
    let ca = qmap.get("sslrootcert").cloned().unwrap_or_default();
    if !ca_file_ok(&ca) {
        return Err(reject(status(
            false,
            "ca_certificate_unavailable",
            "configuration",
            "The trusted CA file is missing, not absolute, not a regular file, or world-writable.",
            "Set sslrootcert to an absolute path of a readable CA certificate that is not world-writable.",
            "tcp",
            None,
        )));
    }
    let database = parsed.path().trim_start_matches('/').to_string();
    let user = parsed.username().to_string();
    let port = parsed.port();
    if database.is_empty() || user.is_empty() || port.is_none() {
        return Err(reject(status(
            false,
            "transport_unsupported_url",
            "configuration",
            "The TCP database URL is missing the host port, database name, or user.",
            "Include one host, an explicit port, the database name, and the user in the URL.",
            "tcp",
            None,
        )));
    }
    Ok(ConnectionPlan {
        kind: "tcp".into(),
        host: tcp_hosts[0].clone(),
        port,
        database,
        user,
        password: parsed.password().map(percent_decode),
        sslrootcert: Some(ca),
        transport: "tcp".into(),
        sqlite: false,
    })
}

fn percent_decode(value: &str) -> String {
    percent_encoding::percent_decode_str(value)
        .decode_utf8_lossy()
        .into_owned()
}

#[allow(deprecated)]
pub fn rustls_tls13_config(ca_path: &str) -> Result<rustls::ClientConfig, String> {
    let mut roots = rustls::RootCertStore::empty();
    let pem = std::fs::read(ca_path).map_err(|e| e.to_string())?;
    for cert in rustls_pki_types::pem::PemObject::pem_slice_iter(&pem) {
        let cert = cert.map_err(|e| e.to_string())?;
        roots.add(cert).map_err(|e| e.to_string())?;
    }
    let mut config = rustls::ClientConfig::builder_with_provider(
        rustls::crypto::ring::default_provider().into(),
    )
    .with_protocol_versions(&[&rustls::version::TLS13])
    .map_err(|e| e.to_string())?
    .with_root_certificates(roots)
    .with_no_client_auth();
    config.alpn_protocols = vec![b"postgresql".to_vec()];
    Ok(config)
}
