"""Application-to-PostgreSQL transport policy.

TCP requires TLS 1.3, verify-full, and a trusted CA file. Loopback TCP is not exempt.
A Unix socket is allowed only with an explicit development exception and a
directory that is not world-writable. There is no GUI; callers get a status envelope.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

import psycopg
from psycopg import pq
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import ConnectionPoolEntry

LOGGER = logging.getLogger("pairclerk.transport")
_LOG_LOCK = threading.Lock()
_LOG_RECENT: dict[tuple[str, str, str], float] = {}
_LOG_WINDOW_SECONDS = 60.0

_TCP_QUERY_KEYS = frozenset(
    {"sslmode", "ssl_min_protocol_version", "ssl_max_protocol_version", "sslrootcert", "connect_timeout"}
)
_SOCKET_QUERY_KEYS = frozenset({"host", "port", "pairclerk_transport", "connect_timeout"})
_ENV_OVERRIDES = (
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
)
_MIN_LIBPQ = 120000


class TransportSecurityError(ValueError):
    """Safe failure. The message and status contain no DSN, password, path, or key material."""

    def __init__(self, status: TransportStatus) -> None:
        super().__init__(status.summary)
        self.status = status
        self.exit_code = 2


@dataclass(frozen=True)
class TransportStatus:
    ready: bool
    blocked: bool
    severity: str
    code: str
    phase: str
    summary: str
    action: str
    correlation_id: str
    timestamp: str
    transport: str
    negotiated_protocol: str | None

    def as_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "automatic_linking": False,
            "blocked": self.blocked,
            "code": self.code,
            "correlation_id": self.correlation_id,
            "gui_delivered": False,
            "negotiated_protocol": self.negotiated_protocol,
            "phase": self.phase,
            "ready": self.ready,
            "severity": self.severity,
            "summary": self.summary,
            "timestamp": self.timestamp,
            "transport": self.transport,
        }


@dataclass(frozen=True)
class ConnectionPlan:
    kind: str
    conn_kwargs: dict[str, object]
    sqlalchemy_url: str
    transport: str


def reset_transport_log_window() -> None:
    with _LOG_LOCK:
        _LOG_RECENT.clear()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _status(
    *,
    ready: bool,
    code: str,
    phase: str,
    summary: str,
    action: str,
    transport: str = "unspecified",
    negotiated_protocol: str | None = None,
) -> TransportStatus:
    return TransportStatus(
        ready=ready,
        blocked=not ready,
        severity="ready" if ready else "action_required",
        code=code,
        phase=phase,
        summary=summary,
        action=action,
        correlation_id=uuid.uuid4().hex,
        timestamp=_now(),
        transport=transport,
        negotiated_protocol=negotiated_protocol,
    )


def emit_transport_status(status: TransportStatus) -> None:
    """Log the first event for a code. Later duplicates in the window are not repeated."""
    import time

    key = (status.code, status.phase, status.transport)
    now = time.monotonic()
    with _LOG_LOCK:
        previous = _LOG_RECENT.get(key)
        if previous is not None and now - previous < _LOG_WINDOW_SECONDS:
            return
        _LOG_RECENT[key] = now
    LOGGER.info("%s", json.dumps(status.as_dict(), sort_keys=True))


def _reject(status: TransportStatus) -> None:
    emit_transport_status(status)
    raise TransportSecurityError(status)


def _query_pairs(url: str) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(url).query, keep_blank_values=True)


def _require_client() -> None:
    try:
        version = pq.version()
        keywords = {opt.keyword.decode() for opt in pq.Conninfo.get_defaults()}
    except Exception:
        _reject(
            _status(
                ready=False,
                code="tls_client_unsupported",
                phase="configuration",
                summary="The PostgreSQL client cannot enforce TLS 1.3.",
                action="Install a current psycopg binary build linked to libpq 12 or newer and OpenSSL with TLS 1.3.",
            )
        )
    if version < _MIN_LIBPQ or "ssl_min_protocol_version" not in keywords:
        _reject(
            _status(
                ready=False,
                code="tls_client_unsupported",
                phase="configuration",
                summary="The PostgreSQL client cannot enforce TLS 1.3.",
                action="Install a current psycopg binary build linked to libpq 12 or newer and OpenSSL with TLS 1.3.",
            )
        )


def _reject_environment_overrides() -> None:
    present = [name for name in _ENV_OVERRIDES if os.getenv(name, "").strip()]
    if present:
        _reject(
            _status(
                ready=False,
                code="transport_env_override_rejected",
                phase="configuration",
                summary="Environment settings that can change the database host or TLS policy are set.",
                action=(
                    "Unset PostgreSQL host, service, and SSL environment variables. "
                    "Put only the enforced TLS parameters in the database URL."
                ),
            )
        )


def _ca_file_ok(path: str) -> bool:
    if not path or not os.path.isabs(path):
        return False
    try:
        info = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_mode & stat.S_IWOTH:
        return False
    return os.access(path, os.R_OK)


def _socket_dir_ok(path: str) -> bool:
    if not path or not os.path.isabs(path):
        return False
    try:
        info = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    return info.st_mode & stat.S_IWOTH == 0


def _timeout(value: str) -> int:
    if not value.isdigit():
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_parameter",
                phase="configuration",
                summary="A connection parameter is not in the supported set.",
                action="Remove unsupported database URL parameters. connect_timeout must be a whole number of seconds from 1 to 60.",
            )
        )
    number = int(value)
    if number < 1 or number > 60:
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_parameter",
                phase="configuration",
                summary="A connection parameter is not in the supported set.",
                action="Use a connect_timeout from 1 to 60 seconds, or omit it.",
            )
        )
    return number


def plan_connection(url: str) -> ConnectionPlan:
    """Validate a URL. This does not open a socket."""
    _require_client()
    _reject_environment_overrides()
    if not isinstance(url, str) or not url.startswith(("postgresql+psycopg://", "postgresql://", "postgres://")):
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_url",
                phase="configuration",
                summary="The database URL is not a supported PostgreSQL URL.",
                action="Use a postgresql+psycopg URL with the TLS parameters required for TCP, or the explicit Unix-socket development exception.",
            )
        )
    pairs = _query_pairs(url)
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        _reject(
            _status(
                ready=False,
                code="transport_conflicting_parameters",
                phase="configuration",
                summary="The database URL repeats a connection parameter.",
                action="Specify each connection parameter once.",
            )
        )
    query = dict(pairs)
    try:
        parsed = make_url(url)
    except Exception:
        _reject(
            _status(
                ready=False,
                code="transport_url_unreadable",
                phase="configuration",
                summary="The database URL could not be read.",
                action="Replace the database URL with a single postgresql+psycopg URL. Do not use a service file or keyword connection string.",
            )
        )
    host_values = []
    if parsed.host:
        host_values.append(parsed.host)
    query_host = query.get("host", "")
    if query_host and query_host not in host_values:
        host_values.append(query_host)
    if any("," in value for value in host_values):
        _reject(
            _status(
                ready=False,
                code="transport_multi_host_rejected",
                phase="configuration",
                summary="Multiple database hosts are not supported.",
                action="Use one database host. Configure failover outside this application.",
            )
        )
    socket_hosts = [value for value in host_values if value.startswith("/")]
    tcp_hosts = [value for value in host_values if not value.startswith("/")]
    exception = query.get("pairclerk_transport", "")
    if exception not in {"", "unix-socket-dev"}:
        code = "transport_loopback_not_exempt" if "loopback" in exception or "insecure" in exception else "unix_socket_exception_invalid"
        _reject(
            _status(
                ready=False,
                code=code,
                phase="configuration",
                transport="tcp" if tcp_hosts else "unspecified",
                summary="Loopback TCP is not exempt from TLS, and the socket exception value is not recognized.",
                action="Use TLS 1.3 with verify-full for every TCP host, including loopback. The only socket value is unix-socket-dev.",
            )
        )
    if socket_hosts and tcp_hosts:
        _reject(
            _status(
                ready=False,
                code="unix_socket_tcp_conflict",
                phase="configuration",
                summary="The database URL mixes a Unix socket with a TCP host.",
                action="Choose either one TCP host with TLS 1.3 or the Unix-socket development exception.",
            )
        )
    if len(socket_hosts) > 1 or len(tcp_hosts) > 1:
        _reject(
            _status(
                ready=False,
                code="transport_multi_host_rejected",
                phase="configuration",
                summary="Multiple database hosts are not supported.",
                action="Use one database host.",
            )
        )
    if exception == "unix-socket-dev":
        return _plan_socket(parsed, query, socket_hosts[0] if socket_hosts else "")
    if socket_hosts:
        _reject(
            _status(
                ready=False,
                code="unix_socket_exception_required",
                phase="configuration",
                transport="unix-socket",
                summary="A Unix socket requires the explicit development exception.",
                action="Add pairclerk_transport=unix-socket-dev only for a local development socket, or use TCP with TLS 1.3.",
            )
        )
    if not tcp_hosts:
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_url",
                phase="configuration",
                summary="The database URL does not name one TCP host or one Unix socket.",
                action="Set one TCP host and the TLS 1.3 parameters, or use the Unix-socket development exception.",
            )
        )
    return _plan_tcp(parsed, query, tcp_hosts[0])


def _plan_socket(parsed, query: dict[str, str], socket_dir: str) -> ConnectionPlan:
    unknown = set(query) - _SOCKET_QUERY_KEYS
    if unknown or not socket_dir:
        _reject(
            _status(
                ready=False,
                code="unix_socket_exception_invalid",
                phase="configuration",
                transport="unix-socket",
                summary="The Unix-socket development exception is incomplete or has extra parameters.",
                action="Use only the socket directory, pairclerk_transport=unix-socket-dev, and an optional connect_timeout.",
            )
        )
    if not _socket_dir_ok(socket_dir):
        _reject(
            _status(
                ready=False,
                code="unix_socket_permissions_rejected",
                phase="configuration",
                transport="unix-socket",
                summary="The Unix socket directory is missing or world-writable.",
                action="Point the development exception at an absolute socket directory that is not world-writable.",
            )
        )
    if not parsed.database or not parsed.username:
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_url",
                phase="configuration",
                transport="unix-socket",
                summary="The database URL is missing the database name or user.",
                action="Include the database name and user. Do not rely on environment defaults.",
            )
        )
    kwargs: dict[str, object] = {
        "host": socket_dir,
        "dbname": parsed.database,
        "user": parsed.username,
    }
    if parsed.password:
        kwargs["password"] = parsed.password
    if "port" in query:
        if not query["port"].isdigit() or not 1 <= int(query["port"]) <= 65535:
            _reject(
                _status(
                    ready=False,
                    code="transport_unsupported_parameter",
                    phase="configuration",
                    transport="unix-socket",
                    summary="The Unix socket port is not a valid TCP port number.",
                    action="Set port to the server port used in the socket filename, from 1 to 65535.",
                )
            )
        kwargs["port"] = int(query["port"])
    if "connect_timeout" in query:
        kwargs["connect_timeout"] = _timeout(query["connect_timeout"])
    safe_url = "postgresql+psycopg:///" + parsed.database
    return ConnectionPlan("unix", kwargs, safe_url, "unix-socket")


def _plan_tcp(parsed, query: dict[str, str], host: str) -> ConnectionPlan:
    unknown = set(query) - _TCP_QUERY_KEYS
    if unknown or parsed.query.get("hostaddr"):
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_parameter",
                phase="configuration",
                transport="tcp",
                summary="The database URL contains a parameter this application does not accept.",
                action="Remove hostaddr, service, options, and every SSL parameter other than sslmode, ssl_min_protocol_version, sslrootcert, and optional ssl_max_protocol_version.",
            )
        )
    if query.get("sslmode") != "verify-full":
        _reject(
            _status(
                ready=False,
                code="sslmode_not_verify_full",
                phase="configuration",
                transport="tcp",
                summary="TCP database connections must authenticate the server certificate and hostname.",
                action="Set sslmode=verify-full. Do not use disable, allow, prefer, require, or verify-ca.",
            )
        )
    if query.get("ssl_min_protocol_version") != "TLSv1.3":
        _reject(
            _status(
                ready=False,
                code="tls_min_version_required",
                phase="configuration",
                transport="tcp",
                summary="TCP database connections must set TLS 1.3 as the minimum protocol.",
                action="Set ssl_min_protocol_version=TLSv1.3. There is no TLS 1.2 exception.",
            )
        )
    if "ssl_max_protocol_version" in query and query["ssl_max_protocol_version"] != "TLSv1.3":
        _reject(
            _status(
                ready=False,
                code="tls_max_version_conflict",
                phase="configuration",
                transport="tcp",
                summary="The maximum TLS version conflicts with the TLS 1.3 minimum.",
                action="Omit ssl_max_protocol_version or set it to TLSv1.3.",
            )
        )
    ca_path = query.get("sslrootcert", "")
    if not _ca_file_ok(ca_path):
        _reject(
            _status(
                ready=False,
                code="ca_certificate_unavailable",
                phase="configuration",
                transport="tcp",
                summary="The trusted CA file is missing, not absolute, not a regular file, or world-writable.",
                action="Set sslrootcert to an absolute path of a readable CA certificate that is not world-writable.",
            )
        )
    if not parsed.database or not parsed.username or not parsed.port:
        _reject(
            _status(
                ready=False,
                code="transport_unsupported_url",
                phase="configuration",
                transport="tcp",
                summary="The TCP database URL is missing the host port, database name, or user.",
                action="Include one host, an explicit port, the database name, and the user in the URL.",
            )
        )
    kwargs: dict[str, object] = {
        "host": host,
        "port": int(parsed.port),
        "dbname": parsed.database,
        "user": parsed.username,
        "sslmode": "verify-full",
        "ssl_min_protocol_version": "TLSv1.3",
        "sslrootcert": ca_path,
    }
    if parsed.password:
        kwargs["password"] = parsed.password
    if "ssl_max_protocol_version" in query:
        kwargs["ssl_max_protocol_version"] = "TLSv1.3"
    if "connect_timeout" in query:
        kwargs["connect_timeout"] = _timeout(query["connect_timeout"])
    return ConnectionPlan("tcp", kwargs, _public_tcp_url(parsed), "tcp")


def _public_tcp_url(parsed) -> str:
    """Engine label without userinfo or TLS material."""
    return f"postgresql+psycopg://{parsed.host}:{parsed.port}/{parsed.database}"


def _classify_driver_error(exc: Exception, plan: ConnectionPlan) -> TransportStatus:
    text_value = " ".join(str(part).casefold() for part in (exc.__class__.__name__, str(exc))[:2])
    # Do not copy the driver text. Match only broad, stable signatures.
    if "password authentication failed" in text_value or "authentication failed" in text_value:
        code, summary, action = (
            "database_authentication_rejected",
            "The database rejected the role credentials. The negotiated TLS version was not read.",
            "Check the database role credentials. This is not a reason to disable TLS.",
        )
    elif "does not exist" in text_value and "database" in text_value:
        code, summary, action = (
            "database_unavailable",
            "The database could not be opened. The negotiated TLS version was not read.",
            "Check that the named database exists. Do not weaken TLS to retry.",
        )
    elif "does not match" in text_value or "name mismatch" in text_value or "hostname" in text_value:
        code, summary, action = (
            "tls_hostname_rejected",
            "The database certificate name does not match the host in the URL.",
            "Use the hostname that appears in the certificate. Loopback TCP is not exempt.",
        )
    elif "certificate verify failed" in text_value or "self signed" in text_value or "unknown ca" in text_value or "unable to get local issuer" in text_value:
        code, summary, action = (
            "tls_peer_not_authenticated",
            "The database certificate was not accepted from the configured CA.",
            "Point sslrootcert at the CA that issued the server certificate.",
        )
    elif "protocol version" in text_value or "tlsv1 alert" in text_value or "unsupported protocol" in text_value:
        code, summary, action = (
            "tls_protocol_rejected",
            "The database did not negotiate TLS 1.3. The server's protocol was not read.",
            "Configure the server for TLS 1.3 and keep ssl_min_protocol_version=TLSv1.3.",
        )
    elif "ssl" in text_value or "tls" in text_value or "server does not support" in text_value or "connection reset" in text_value:
        code, summary, action = (
            "tls_negotiation_failed",
            "The database connection did not negotiate TLS. The negotiated version was not read.",
            "Require TLS on the server and reject non-TLS lines in the server access rules.",
        )
    else:
        code, summary, action = (
            "tls_handshake_failed",
            "The database handshake failed. The negotiated TLS version was not read.",
            "Check the server TLS configuration. Do not disable certificate or hostname checks.",
        )
    return _status(
        ready=False,
        code=code,
        phase="negotiation" if code != "tls_peer_not_authenticated" and code != "tls_hostname_rejected" else "verification",
        summary=summary,
        action=action,
        transport=plan.transport,
        negotiated_protocol=None,
    )


def _read_ssl(connection) -> tuple[bool | None, str | None]:
    try:
        row = connection.execute(
            "SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        ).fetchone()
    finally:
        if not getattr(connection, "autocommit", False):
            connection.rollback()
    if row is None:
        return None, None
    ssl_on, version = row[0], row[1]
    if version is not None:
        version = str(version)
    return bool(ssl_on), version


def _verify(connection, plan: ConnectionPlan) -> TransportStatus:
    try:
        ssl_on, version = _read_ssl(connection)
    except Exception:
        status = _status(
            ready=False,
            code="tls_negotiation_unverified",
            phase="verification",
            summary="The connection was opened but the negotiated TLS version could not be read.",
            action="Allow the application role to read pg_stat_ssl. Do not assume the connection is ready.",
            transport=plan.transport,
        )
        _reject(status)
    if plan.kind == "unix":
        status = _status(
            ready=True,
            code="transport_ready",
            phase="verification",
            summary="Development Unix socket connected. This path is not TLS.",
            action="Use TCP with TLS 1.3 outside local development.",
            transport="unix-socket",
            negotiated_protocol=version if ssl_on else None,
        )
        emit_transport_status(status)
        return status
    if ssl_on is not True or not version:
        _reject(
            _status(
                ready=False,
                code="tls_not_negotiated",
                phase="verification",
                summary="The server reported that TLS was not negotiated.",
                action="Turn on server TLS, set the minimum to TLS 1.3, and reject non-TLS access rules.",
                transport="tcp",
                negotiated_protocol=None,
            )
        )
    if version != "TLSv1.3":
        _reject(
            _status(
                ready=False,
                code="tls_negotiated_protocol_rejected",
                phase="verification",
                summary="The server reported a negotiated TLS version other than TLS 1.3.",
                action="Set the server minimum protocol to TLS 1.3 and keep the client minimum at TLS 1.3.",
                transport="tcp",
                negotiated_protocol=version,
            )
        )
    status = _status(
        ready=True,
        code="transport_ready",
        phase="verification",
        summary="PostgreSQL negotiated TLS 1.3 and the certificate name was checked.",
        action="No transport change is required.",
        transport="tcp",
        negotiated_protocol=version,
    )
    emit_transport_status(status)
    return status


def connect_once(plan: ConnectionPlan):
    try:
        connection = psycopg.connect(**plan.conn_kwargs)
    except TransportSecurityError:
        raise
    except Exception as exc:
        failure = _classify_driver_error(exc, plan)
        emit_transport_status(failure)
        raise TransportSecurityError(failure) from None
    try:
        _verify(connection, plan)
    except Exception:
        connection.close()
        raise
    connection._pairclerk_transport_checked = True
    return connection


def database(url: str, *, isolation_level: str | None = None) -> Engine:
    """Return an engine only after one connection has negotiated the required transport."""
    plan = plan_connection(url)
    holder = {"plan": plan}

    def creator():
        return connect_once(holder["plan"])

    options: dict[str, object] = {"creator": creator, "pool_pre_ping": True, "hide_parameters": True}
    if isolation_level:
        options["isolation_level"] = isolation_level
    engine = create_engine(plan.sqlalchemy_url, **options)
    engine.pairclerk_source_url = url

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record: ConnectionPoolEntry) -> None:
        if getattr(dbapi_connection, "_pairclerk_transport_checked", False):
            return
        _verify(dbapi_connection, holder["plan"])
        dbapi_connection._pairclerk_transport_checked = True

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except TransportSecurityError:
        engine.dispose()
        raise
    except Exception as exc:
        engine.dispose()
        failure = _classify_driver_error(exc, plan)
        emit_transport_status(failure)
        raise TransportSecurityError(failure) from None
    return engine


def transport_check(url: str) -> TransportStatus:
    plan = plan_connection(url)
    connection = connect_once(plan)
    connection.close()
    negotiated = None
    summary = "Development Unix socket connected. This path is not TLS."
    action = "Use TCP with TLS 1.3 outside local development."
    if plan.kind == "tcp":
        summary = "PostgreSQL negotiated TLS 1.3 and the certificate name was checked."
        action = "No transport change is required."
        negotiated = "TLSv1.3"
    return _status(
        ready=True,
        code="transport_ready",
        phase="verification",
        summary=summary,
        action=action,
        transport=plan.transport,
        negotiated_protocol=negotiated if plan.kind == "tcp" else None,
    )
