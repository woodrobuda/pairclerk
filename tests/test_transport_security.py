"""TLS 1.3 transport enforcement. Author-written regression evidence, not certification."""

import json
import logging
import os
import subprocess
from urllib.parse import quote

import psycopg
import pytest

from pairclerk.repository import migrate
from pairclerk.transport_security import (
    TransportSecurityError,
    plan_connection,
    reset_transport_log_window,
)
from tests.pg_tls_harness import server_bin, start_cluster

MARKER_TEXT = "CANARY-ROLE-MATERIAL-91"
CANARY_PATH = "marker-ca.pem"


def _assert_safe(blob: str) -> None:
    assert MARKER_TEXT not in blob
    assert CANARY_PATH not in blob
    assert "BEGIN CERTIFICATE" not in blob
    assert "postgresql+psycopg://" not in blob
    assert "sslrootcert" not in blob


def test_weak_tcp_urls_are_rejected_before_a_socket(monkeypatch):
    calls = {"connect": 0}

    def fail_connect(**_kwargs):
        calls["connect"] += 1
        raise AssertionError("socket opened")

    monkeypatch.setattr("pairclerk.transport_security.psycopg.connect", fail_connect)
    samples = [
        "postgresql+psycopg://role:secret@127.0.0.1:5432/pairclerk_test?sslmode=disable",
        "postgresql+psycopg://role:secret@localhost:5432/pairclerk_test?sslmode=require&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@localhost:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.2&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@localhost,127.0.0.1:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem",
        "postgresql+psycopg://role:secret@127.0.0.1:5432/pairclerk_test?sslmode=verify-full&ssl_min_protocol_version=TLSv1.3&sslrootcert=/tmp/ca.pem&pairclerk_transport=insecure-loopback",
    ]
    codes = []
    for sample in samples:
        with pytest.raises(TransportSecurityError) as caught:
            plan_connection(sample)
        codes.append(caught.value.status.code)
        blob = json.dumps(caught.value.status.as_dict())
        _assert_safe(blob)
        assert caught.value.status.ready is False
        assert caught.value.status.blocked is True
        assert caught.value.status.severity == "action_required"
        assert caught.value.status.negotiated_protocol is None
        assert "secret" not in blob
    assert calls["connect"] == 0
    assert "sslmode_not_verify_full" in codes
    assert "tls_min_version_required" in codes
    assert "transport_multi_host_rejected" in codes
    assert "transport_loopback_not_exempt" in codes


def test_world_writable_socket_directory_is_rejected(tmp_path):
    socket_dir = tmp_path / "sock"
    socket_dir.mkdir()
    socket_dir.chmod(0o777)
    url = (
        "postgresql+psycopg://role@/pairclerk_test?host="
        f"{quote(str(socket_dir), safe='')}&pairclerk_transport=unix-socket-dev"
    )
    with pytest.raises(TransportSecurityError) as caught:
        plan_connection(url)
    assert caught.value.status.code == "unix_socket_permissions_rejected"


def test_environment_override_is_rejected_before_connect(monkeypatch):
    monkeypatch.setenv("PGSSLMODE", "disable")
    with pytest.raises(TransportSecurityError) as caught:
        plan_connection("postgresql+psycopg://role@localhost:1/db")
    assert caught.value.status.code == "transport_env_override_rejected"
    assert caught.value.status.phase == "configuration"


def test_policy_rejection_is_logged_once_and_cli_exits_nonzero(monkeypatch, caplog, capsys):
    reset_transport_log_window()
    caplog.set_level(logging.INFO, logger="pairclerk.transport")
    url = f"postgresql+psycopg://role:{quote(MARKER_TEXT, safe='')}@127.0.0.1:9/pairclerk_test?sslmode=disable&sslrootcert={quote(CANARY_PATH, safe='')}"
    monkeypatch.setattr("sys.argv", ["pairclerk", "migrate", "--database-url", url])
    from pairclerk.cli import main

    with pytest.raises(SystemExit) as caught:
        main()
    assert caught.value.code == 2
    captured = capsys.readouterr()
    _assert_safe(captured.err)
    _assert_safe(captured.out)
    assert captured.out == ""
    envelope = json.loads(captured.err)
    assert envelope["code"] == "sslmode_not_verify_full"
    assert envelope["gui_delivered"] is False
    assert envelope["automatic_linking"] is False
    assert "Set sslmode=verify-full" in envelope["action"]
    logged = [record.message for record in caplog.records if record.name == "pairclerk.transport"]
    assert len(logged) == 1
    _assert_safe(logged[0])
    with pytest.raises(SystemExit):
        main()
    logged_again = [record.message for record in caplog.records if record.name == "pairclerk.transport"]
    assert len(logged_again) == 1


def test_tls13_success_and_negative_handshakes(monkeypatch):
    monkeypatch.delenv("PGSSLMODE", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    primary = start_cluster("tls13")
    older = start_cluster("tls12")
    plain = start_cluster("plaintext")
    socket_cluster = start_cluster("socket")
    try:
        from pairclerk.transport_security import transport_check

        ready = transport_check(primary.tcp_url())
        assert ready.ready is True
        assert ready.negotiated_protocol == "TLSv1.3"
        assert ready.code == "transport_ready"
        observed = psycopg.connect(
            host="localhost",
            port=primary.port,
            dbname=primary.database,
            user=primary.user,
            password=primary.password,
            sslmode="verify-full",
            ssl_min_protocol_version="TLSv1.3",
            sslrootcert=str(primary.ca_cert),
        )
        row = observed.execute("SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()
        observed.close()
        assert row[0] is True and row[1] == "TLSv1.3"
        refused = subprocess.run(
            [
                str(server_bin() / "psql"),
                "-h",
                "127.0.0.1",
                "-p",
                str(primary.port),
                "-U",
                primary.user,
                "-d",
                primary.database,
                "-c",
                "SELECT 1",
            ],
            capture_output=True,
            env={**os.environ, "PGPASSWORD": primary.password, "PGSSLMODE": "disable"},
            check=False,
        )
        assert refused.returncode != 0
        with pytest.raises(TransportSecurityError) as limited:
            transport_check(older.tcp_url(minimum="TLSv1.3"))
        assert limited.value.status.code in {"tls_protocol_rejected", "tls_negotiation_failed", "tls_handshake_failed"}
        assert limited.value.status.negotiated_protocol is None
        _assert_safe(json.dumps(limited.value.status.as_dict()))
        with pytest.raises(TransportSecurityError) as clear:
            transport_check(plain.tcp_url())
        assert clear.value.status.negotiated_protocol is None
        assert clear.value.status.phase in {"negotiation", "verification"}
        wrong_ca = start_cluster("tls13")
        try:
            with pytest.raises(TransportSecurityError) as untrusted:
                transport_check(primary.tcp_url(ca=wrong_ca.ca_cert))
            assert untrusted.value.status.code == "tls_peer_not_authenticated"
            assert untrusted.value.status.phase == "verification"
        finally:
            wrong_ca.stop()
        with pytest.raises(TransportSecurityError) as wrong_name:
            transport_check(primary.tcp_url(host="127.0.0.1"))
        assert wrong_name.value.status.code == "tls_hostname_rejected"
        socket_ready = transport_check(socket_cluster.socket_url())
        assert socket_ready.transport == "unix-socket"
        assert socket_ready.negotiated_protocol is None
        with pytest.raises(TransportSecurityError) as bare_socket:
            plan_connection(
                f"postgresql+psycopg://{socket_cluster.user}@/{socket_cluster.database}?host={quote(str(socket_cluster.socket_dir), safe='')}"
            )
        assert bare_socket.value.status.code == "unix_socket_exception_required"
        assert migrate(primary.tcp_url())
    finally:
        primary.stop()
        older.stop()
        plain.stop()
        socket_cluster.stop()
