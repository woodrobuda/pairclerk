"""Local-only experiment commands. Does not run inference or send identity payloads."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from .difficult_baseline import write_report
from .evaluate import write_baseline
from .repository import (
    database,
    migrate,
    open_reviews,
    resolve_distinct,
    review_merge,
    validate_runtime_configuration,
)
from .review_console import ROLES, new_user_entry
from .transport_security import (
    TransportSecurityError,
    _status,
    emit_transport_status,
    transport_check,
)
from .web import DEFAULT_UI_PORT, create_ui
from .webui import add_ui_arguments, serve_ui


def _blocked(code: str, summary: str, action: str) -> TransportSecurityError:
    status = _status(ready=False, code=code, phase="configuration", summary=summary, action=action)
    emit_transport_status(status)
    return TransportSecurityError(status)


def _read_url(args) -> str:
    file_value = getattr(args, "database_url_file", "") or ""
    direct = getattr(args, "database_url", "") or ""
    if file_value and direct:
        raise _blocked(
            "transport_conflicting_parameters",
            "Both a database URL and a URL file were provided.",
            "Pass only one of --database-url or --database-url-file.",
        )
    if file_value:
        try:
            return Path(file_value).read_text().strip()
        except OSError:
            raise _blocked(
                "transport_url_unreadable",
                "The database URL file could not be read.",
                "Pass a readable file containing one database URL, or pass the URL on the command line.",
            ) from None
    return direct or os.getenv("PAIRCLERK_DATABASE_URL", "")


def _emit_blocked(exc: TransportSecurityError) -> None:
    sys.stderr.write(json.dumps(exc.status.as_dict(), sort_keys=True) + "\n")
    raise SystemExit(exc.exit_code)


def main() -> None:
    parser = argparse.ArgumentParser(prog="pairclerk", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    eval_parser = sub.add_parser("evaluate", help="Measure seeded synthetic held-out data")
    eval_parser.add_argument("--output", type=Path, default=Path("docs/evaluation.json"))
    difficult_parser = sub.add_parser(
        "difficult-baseline",
        help="Write the offline synthetic difficult-case and simulated advisory report",
    )
    difficult_parser.add_argument(
        "--output", type=Path, default=Path("docs/difficult_case_baseline.json")
    )
    candidate_parser = sub.add_parser(
        "candidate-check",
        help="Build a private source candidate and audit the actual archives",
    )
    candidate_parser.add_argument("--root", type=Path, default=Path("."))
    candidate_parser.add_argument("--output", type=Path, required=True)
    sub.add_parser(
        "public-release",
        help="Blocked: no project license is selected and release is not authorized",
    )
    manifest_parser = sub.add_parser("manifest", help="Validate copied synthetic fixture hashes")
    manifest_parser.add_argument(
        "directory", type=Path, nargs="?", default=Path("tests/fixtures/legacy")
    )
    db_parser = sub.add_parser("migrate", help="Apply forward-only PostgreSQL schema migrations")
    db_parser.add_argument("--database-url", default="")
    db_parser.add_argument("--database-url-file", default="")
    check_parser = sub.add_parser("transport-check", help="Check PostgreSQL TLS before use")
    check_parser.add_argument("--database-url", default="")
    check_parser.add_argument("--database-url-file", default="")
    review = sub.add_parser("reviews", help="Print tenant-scoped non-identity review summaries")
    review.add_argument("tenant")
    distinct = sub.add_parser("reject", help="Mark a reviewed candidate distinct")
    distinct.add_argument("tenant")
    distinct.add_argument("review_id", type=int)
    distinct.add_argument("--reviewer", required=True)
    distinct.add_argument("--rationale", required=True)
    accept = sub.add_parser("accept", help="Human authorization required: merge reviewed clusters")
    accept.add_argument("tenant")
    accept.add_argument("review_id", type=int)
    accept.add_argument("--reviewer", required=True)
    accept.add_argument("--rationale", required=True)
    ui_parser = sub.add_parser(
        "ui", help="Run the tenant-scoped review web console (loopback; see docs/WEB_UI.md)"
    )
    add_ui_arguments(ui_parser, DEFAULT_UI_PORT)
    user_parser = sub.add_parser(
        "ui-user", help="Create a review-console sign-in token and its PAIRCLERK_UI_USERS entry"
    )
    user_parser.add_argument("--actor", required=True)
    user_parser.add_argument("--role", choices=ROLES, default="viewer")
    user_parser.add_argument("--tenant", action="append", required=True)
    args = parser.parse_args()
    if args.command == "ui-user":
        token, entry = new_user_entry(args.actor, args.role, args.tenant)
        print(json.dumps({"token_shown_once": token, "PAIRCLERK_UI_USERS_entry": entry}, indent=2))
        return
    try:
        validate_runtime_configuration()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if args.command == "evaluate":
        print(json.dumps(write_baseline(args.output), indent=2, sort_keys=True))
    elif args.command == "difficult-baseline":
        report = write_report(args.output)
        print(
            {
                "advisory_responses": report["advisory"]["responses_are"],
                "executed_links": report["executed_links"],
                "live_model_connected": report["advisory"]["live_model_connected"],
                "output": str(args.output),
            }
        )
    elif args.command == "manifest":
        expected = json.loads((args.directory / "SHA256SUMS.json").read_text())
        print(
            {
                "files": [
                    {
                        "name": filename,
                        "matches": hashlib.sha256(
                            (args.directory / filename).read_bytes()
                        ).hexdigest()
                        == digest,
                    }
                    for filename, digest in expected["files"].items()
                ]
            }
        )
    elif args.command == "transport-check":
        try:
            url = _read_url(args)
            if not url:
                raise _blocked(
                    "transport_unsupported_url",
                    "No database URL was provided.",
                    "Pass --database-url, --database-url-file, or PAIRCLERK_DATABASE_URL.",
                )
            print(json.dumps(transport_check(url).as_dict(), sort_keys=True))
        except TransportSecurityError as exc:
            _emit_blocked(exc)
    elif args.command == "migrate":
        try:
            url = _read_url(args)
            if not url:
                raise _blocked(
                    "transport_unsupported_url",
                    "No database URL was provided.",
                    "Pass --database-url, --database-url-file, or PAIRCLERK_DATABASE_URL.",
                )
            print({"applied": migrate(url)})
        except TransportSecurityError as exc:
            _emit_blocked(exc)
    else:
        url = os.getenv("PAIRCLERK_DATABASE_URL", "")
        if not url:
            raise SystemExit(
                "PAIRCLERK_DATABASE_URL is required (no legacy or administrative default)."
            )
        try:
            engine = database(url)
        except TransportSecurityError as exc:
            _emit_blocked(exc)
        if args.command == "ui":
            serve_ui(create_ui(engine), args, "pairclerk")
            return
        with engine.begin() as conn:
            if args.command == "reviews":
                print([dict(row._mapping) for row in open_reviews(conn, args.tenant)])
            elif args.command == "reject":
                resolve_distinct(conn, args.tenant, args.review_id, args.reviewer, args.rationale)
                print({"resolved": "distinct", "review_id": args.review_id})
            else:
                edge = review_merge(
                    conn, args.tenant, args.review_id, args.reviewer, args.rationale
                )
                print({"resolved": "merged", "review_id": args.review_id, "merge_edge": edge})


if __name__ == "__main__":
    main()
