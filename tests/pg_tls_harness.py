"""Ephemeral PostgreSQL clusters for transport tests. Certificates are not committed."""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import textwrap
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote


def server_bin() -> Path:
    matches = sorted(Path("/usr/lib/postgresql").glob("*/bin/initdb"))
    if not matches:
        raise RuntimeError("PostgreSQL server binaries are not installed")
    return matches[-1].parent


@dataclass
class Cluster:
    root: Path
    mode: str
    port: int
    user: str
    password: str
    database: str
    ca_cert: Path
    socket_dir: Path

    def tcp_url(self, *, host: str = "localhost", sslmode: str = "verify-full", minimum: str = "TLSv1.3", ca: Path | None = None) -> str:
        query = (
            f"sslmode={quote(sslmode, safe='')}"
            f"&ssl_min_protocol_version={quote(minimum, safe='')}"
            f"&sslrootcert={quote(str(ca or self.ca_cert), safe='')}"
        )
        return (
            f"postgresql+psycopg://{quote(self.user, safe='')}:"
            f"{quote(self.password, safe='')}@{host}:{self.port}/{self.database}?{query}"
        )

    def socket_url(self) -> str:
        return (
            f"postgresql+psycopg://{quote(self.user, safe='')}:"
            f"{quote(self.password, safe='')}@/{self.database}"
            f"?host={quote(str(self.socket_dir), safe='')}&port={self.port}&pairclerk_transport=unix-socket-dev"
        )

    def stop(self) -> None:
        subprocess.run(
            [str(server_bin() / "pg_ctl"), "-D", str(self.root / "data"), "-m", "immediate", "stop"],
            check=False,
            capture_output=True,
        )
        shutil.rmtree(self.root, ignore_errors=True)


def _run(command: list[str], env: dict[str, str] | None = None) -> None:
    subprocess.run(command, check=True, capture_output=True, env=env)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _certificates(root: Path) -> Path:
    ca_key, ca_cert = root / "ca.key", root / "ca.crt"
    server_key, server_csr, server_cert = root / "server.key", root / "server.csr", root / "server.crt"
    _run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(ca_key), "-out", str(ca_cert), "-days", "2",
            "-subj", "/CN=pairclerk-ephemeral-ca",
        ]
    )
    _run(
        [
            "openssl", "req", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(server_key), "-out", str(server_csr),
            "-subj", "/CN=localhost",
        ]
    )
    extension = root / "san.cnf"
    extension.write_text(
        textwrap.dedent(
            """
            subjectAltName = DNS:localhost
            basicConstraints = CA:FALSE
            keyUsage = digitalSignature, keyEncipherment
            extendedKeyUsage = serverAuth
            """
        ).strip()
        + "\n"
    )
    _run(
        [
            "openssl", "x509", "-req", "-in", str(server_csr),
            "-CA", str(ca_cert), "-CAkey", str(ca_key), "-CAcreateserial",
            "-out", str(server_cert), "-days", "2",
            "-extfile", str(extension),
        ]
    )
    os.chmod(server_key, 0o600)
    os.chmod(ca_key, 0o600)
    return ca_cert


def start_cluster(mode: str) -> Cluster:
    if mode not in {"tls13", "tls12", "plaintext", "socket"}:
        raise ValueError("unknown cluster mode")
    root = Path(os.environ.get("PAIRCLERK_TLS_ROOT", "")) if False else Path(
        __import__("tempfile").mkdtemp(prefix="pairclerk-tls-")
    )
    socket_dir = root / "socket"
    socket_dir.mkdir(mode=0o700)
    password = secrets.token_urlsafe(18)
    user = "mpi_tls"
    database = "pairclerk_test"
    (root / "pw").write_text(password + "\n")
    os.chmod(root / "pw", 0o600)
    _run(
        [
            str(server_bin() / "initdb"), "-D", str(root / "data"),
            "--username", user, "--pwfile", str(root / "pw"),
            "--auth-local", "scram-sha-256", "--auth-host", "scram-sha-256",
            "--encoding", "UTF8",
        ]
    )
    ca_cert = _certificates(root)
    port = _free_port()
    data = root / "data"
    shutil.copy(root / "server.crt", data / "server.crt")
    shutil.copy(root / "server.key", data / "server.key")
    os.chmod(data / "server.key", 0o600)
    ssl = "on"
    minimum = "TLSv1.3"
    maximum = ""
    listen = "127.0.0.1"
    if mode == "tls12":
        minimum, maximum = "TLSv1.2", "TLSv1.2"
    elif mode in {"plaintext", "socket"}:
        ssl = "off"
    if mode == "socket":
        listen = ""
    lines = [
        f"listen_addresses = '{listen}'",
        f"port = {port}",
        f"unix_socket_directories = '{socket_dir}'",
        f"ssl = {ssl}",
        "password_encryption = 'scram-sha-256'",
        "ssl_cert_file = 'server.crt'",
        "ssl_key_file = 'server.key'",
        f"ssl_min_protocol_version = '{minimum}'",
    ]
    if maximum:
        lines.append(f"ssl_max_protocol_version = '{maximum}'")
    (data / "postgresql.conf").write_text("\n".join(lines) + "\n")
    local = "local all all trust\n"
    if mode == "plaintext":
        hba = local + "hostnossl all all 127.0.0.1/32 reject\nhostnossl all all ::1/128 reject\n"
    elif mode == "socket":
        hba = local + "hostnossl all all 127.0.0.1/32 reject\n"
    else:
        hba = local + (
            "hostnossl all all 127.0.0.1/32 reject\n"
            "hostnossl all all ::1/128 reject\n"
            "hostssl all all 127.0.0.1/32 scram-sha-256\n"
            "hostssl all all ::1/128 scram-sha-256\n"
        )
    (data / "pg_hba.conf").write_text(hba)
    _run([str(server_bin() / "pg_ctl"), "-D", str(data), "-l", str(root / "server.log"), "-w", "start"])
    import psycopg

    maintenance = psycopg.connect(host=str(socket_dir), port=port, user="mpi_tls", dbname="postgres")
    maintenance.autocommit = True
    maintenance.execute("CREATE DATABASE pairclerk_test")
    maintenance.close()
    return Cluster(root, mode, port, user, password, database, ca_cert, socket_dir)


def stop_root(root: str) -> None:
    data = Path(root) / "data"
    if data.exists():
        subprocess.run(
            [str(server_bin() / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"],
            check=False,
            capture_output=True,
        )
    shutil.rmtree(root, ignore_errors=True)


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Start or stop an ephemeral TLS test cluster")
    parser.add_argument("--url-file")
    parser.add_argument("--root-file")
    parser.add_argument("--stop-root-file")
    args = parser.parse_args()
    if args.stop_root_file:
        stop_root(Path(args.stop_root_file).read_text().strip())
        return
    if not args.url_file or not args.root_file:
        raise SystemExit(2)
    cluster = start_cluster("tls13")
    Path(args.url_file).write_text(cluster.tcp_url())
    os.chmod(args.url_file, 0o600)
    Path(args.root_file).write_text(str(cluster.root))


if __name__ == "__main__":
    _main()
