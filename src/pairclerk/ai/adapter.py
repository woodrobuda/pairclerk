# Copyright 2026 Roy Woods
"""pairclerk adapter for the read-only AI layer.

The matcher's own posture is unchanged: automatic linking stays off, the matcher has no advisory
provider, and nothing here can review, merge, unmerge or decide. This layer only lets a person ask
questions about configuration, review workload and the evidence behind a candidate pair.

* Local models only: the backend must be a loopback endpoint; remote model hosts are refused even if
  REPO_AI_ALLOW_REMOTE_BACKEND is set, because pairclerk promises no remote LLM calls.
* Tenants must be allow-listed in PAIRCLERK_AI_TENANTS; there is no implicit tenant.
* External record ids, names, identifiers, raw payloads, reviewer names and rationales are never
  returned; candidates are referred to by review/candidate id only.
* Database access goes through pairclerk's TLS transport policy and every transaction is
  ``SET TRANSACTION READ ONLY`` and rolled back.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from pairclerk.config import (
    ALGORITHM_VERSION,
    DEFAULT_CONFIG,
    FIELDS,
    LEVELS,
    NORMALIZATION_VERSION,
    SCORING_PARAMETER_VERSION,
)

from .backend import ChatBackend, backend_from_env
from .killswitch import require_enabled
from .runtime import AdapterSpec, Runtime, build_runtime
from .security import is_loopback
from .tools import Tool

TENANT = {"type": "string", "minLength": 1, "maxLength": 64}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 100, "default": 25}
CONTRIBUTION_KEYS = (
    "field",
    "comparison",
    "contribution",
    "marginal_contribution",
    "m_probability",
    "u_probability",
    "missing",
    "hypothesis",
    "non_scoring",
    "outcome",
)
SYSTEM_PROMPT = """\
Application: pairclerk, a private synthetic-data record-linkage experiment (Fellegi-Sunter-style \
scoring). Scores are uncalibrated log-odds, not match probabilities. Automatic linking is off and \
cannot be enabled; review and link candidates are not merges. Explain configuration, workload and \
per-field evidence. You cannot review, merge, unmerge or decide anything, and you must not suggest \
that a pair is the same person; a named human reviewer decides. Use propose_change only to suggest \
a follow-up for a human.
"""
HOW_TO_APPLY = (
    "A named reviewer decides with `pairclerk accept|reject <tenant> <review_id> --reviewer ... "
    "--rationale ...` after reading the evidence. Nothing was changed by the AI."
)


def local_only_backend(env: Mapping[str, str]) -> ChatBackend | None:
    """pairclerk promises no remote LLM calls: only loopback model endpoints are accepted."""
    if env.get("REPO_AI_ALLOW_REMOTE_BACKEND", "").strip().lower() in {"1", "true", "yes", "on"}:
        raise ValueError("pairclerk accepts only local (loopback) model endpoints")
    base = env.get("REPO_AI_BASE_URL", "").strip()
    if base and not is_loopback(urlsplit(base).hostname or ""):
        raise ValueError("pairclerk accepts only local (loopback) model endpoints")
    return backend_from_env(env)


class MpiTools:
    def __init__(self, engine_factory: Callable[[], Engine], tenants: frozenset[str]) -> None:
        self._factory = engine_factory
        self._engine: Engine | None = None
        self.tenants = tenants

    @contextmanager
    def _read(self, tenant: str) -> Iterator[Connection]:
        if tenant not in self.tenants:
            raise PermissionError("tenant is not enabled for AI access (PAIRCLERK_AI_TENANTS)")
        if self._engine is None:
            self._engine = self._factory()
        try:
            with self._engine.connect() as conn:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                try:
                    yield conn
                finally:
                    conn.rollback()
        except SQLAlchemyError as exc:
            raise LookupError("database query failed") from exc

    def matcher_configuration(self, _args: dict[str, Any]) -> dict[str, Any]:
        cfg = DEFAULT_CONFIG
        return {
            "algorithm_version": ALGORITHM_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "scoring_parameter_version": SCORING_PARAMETER_VERSION,
            "fields": list(FIELDS),
            "levels": list(LEVELS),
            "link_threshold": cfg.link_threshold,
            "review_threshold": cfg.review_threshold,
            "candidate_cap_per_record": cfg.candidate_cap_per_record,
            "use_nysiis": cfg.use_nysiis,
            "name_order_hypothesis": cfg.enable_name_order_hypothesis,
            "automatic_linking": cfg.automatic_linking,
            "score_scale": "uncalibrated_log_odds",
            "notes": [
                "Automatic linking is off and cannot be enabled by configuration.",
                "link_candidate and review are review tasks, not merges.",
                "Thresholds are provisional and chosen on synthetic labels only.",
            ],
            "tenants_enabled_for_ai": sorted(self.tenants),
        }

    def review_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        tenant = {"tenant": args["tenant"]}
        with self._read(args["tenant"]) as conn:

            def grouped(sql: str) -> dict[str, int]:
                return {str(k): int(n) for k, n in conn.execute(text(sql), tenant)}

            return {
                "tenant": args["tenant"],
                "reviews_by_state": grouped(
                    "SELECT state, COUNT(*) FROM review_task WHERE tenant=:tenant GROUP BY state"
                ),
                "open_not_expired": conn.execute(
                    text(
                        "SELECT COUNT(*) FROM review_task WHERE tenant=:tenant AND state='open' "
                        "AND expires_at > CURRENT_TIMESTAMP"
                    ),
                    tenant,
                ).scalar_one(),
                "open_expiring_within_2_days": conn.execute(
                    text(
                        "SELECT COUNT(*) FROM review_task WHERE tenant=:tenant AND state='open' "
                        "AND expires_at > CURRENT_TIMESTAMP "
                        "AND expires_at <= CURRENT_TIMESTAMP + INTERVAL '2 days'"
                    ),
                    tenant,
                ).scalar_one(),
                "candidates_by_proposed_decision": grouped(
                    "SELECT proposed_decision, COUNT(*) FROM candidate_pair WHERE tenant=:tenant "
                    "GROUP BY proposed_decision"
                ),
                "match_runs": conn.execute(
                    text("SELECT COUNT(*) FROM match_run WHERE tenant=:tenant"), tenant
                ).scalar_one(),
                "auto_linked_total": conn.execute(
                    text(
                        "SELECT COALESCE(SUM(auto_linked_count),0) FROM match_run "
                        "WHERE tenant=:tenant"
                    ),
                    tenant,
                ).scalar_one(),
                "merge_edges": conn.execute(
                    text(
                        "SELECT COUNT(*) FROM merge_edge WHERE tenant=:tenant AND inverse_of IS NULL"
                    ),
                    tenant,
                ).scalar_one(),
                "unmerge_edges": conn.execute(
                    text(
                        "SELECT COUNT(*) FROM merge_edge WHERE tenant=:tenant "
                        "AND inverse_of IS NOT NULL"
                    ),
                    tenant,
                ).scalar_one(),
            }

    def open_review_queue(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        with self._read(args["tenant"]) as conn:
            rows = conn.execute(
                text(
                    "SELECT r.id AS review_id, c.id AS candidate_id, c.raw_score, "
                    "c.proposed_decision, c.blocking_passes, c.left_source, c.right_source, "
                    "r.expires_at FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id "
                    "WHERE r.tenant=:tenant AND r.state='open' "
                    "AND r.expires_at > CURRENT_TIMESTAMP ORDER BY c.raw_score DESC LIMIT :limit"
                ),
                {"tenant": args["tenant"], "limit": args["limit"]},
            ).mappings()
            return [
                {
                    **dict(r),
                    "expires_at": r["expires_at"].isoformat(),
                    "raw_score": float(r["raw_score"]),
                }
                for r in rows
            ]

    def explain_review(self, args: dict[str, Any]) -> dict[str, Any]:
        with self._read(args["tenant"]) as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT r.id AS review_id, r.state, c.id AS candidate_id, c.raw_score, "
                        "c.proposed_decision, c.blocking_passes, c.algorithm_version, "
                        "c.per_field_contributions, c.left_source, c.right_source "
                        "FROM review_task r JOIN candidate_pair c ON c.id=r.candidate_id "
                        "WHERE r.tenant=:tenant AND r.id=:review"
                    ),
                    {"tenant": args["tenant"], "review": args["review_id"]},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise LookupError("unknown review for this tenant")
        fields = [
            {k: item.get(k) for k in CONTRIBUTION_KEYS if k in item}
            for item in (row["per_field_contributions"] or [])
            if isinstance(item, dict)
        ]
        return {
            "review_id": row["review_id"],
            "state": row["state"],
            "candidate_id": row["candidate_id"],
            "raw_score": float(row["raw_score"]),
            "score_scale": "uncalibrated_log_odds",
            "proposed_decision": row["proposed_decision"],
            "thresholds": {
                "link": DEFAULT_CONFIG.link_threshold,
                "review": DEFAULT_CONFIG.review_threshold,
            },
            "blocking_passes": row["blocking_passes"],
            "algorithm_version": row["algorithm_version"],
            "sources": [row["left_source"], row["right_source"]],
            "per_field_contributions": fields,
            "automatic_linking_enabled": False,
        }

    def decision_history(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        with self._read(args["tenant"]) as conn:
            rows = conn.execute(
                text(
                    "SELECT id, type, review_id, merge_edge_id, created_at FROM decision "
                    "WHERE tenant=:tenant ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {"tenant": args["tenant"], "limit": args["limit"]},
            ).mappings()
            return [{**dict(r), "created_at": r["created_at"].isoformat()} for r in rows]

    def tools(self) -> list[Tool]:
        obj = "object"
        tenant_only = {
            "type": obj,
            "properties": {"tenant": TENANT},
            "required": ["tenant"],
            "additionalProperties": False,
        }
        tenant_limit = {
            "type": obj,
            "properties": {"tenant": TENANT, "limit": LIMIT},
            "required": ["tenant"],
            "additionalProperties": False,
        }
        return [
            Tool(
                "matcher_configuration",
                "Matcher versions, fields, thresholds and safety flags (no data).",
                self.matcher_configuration,
            ),
            Tool(
                "review_overview",
                "Review workload counts for one tenant (states, expiring, runs, merges).",
                self.review_overview,
                tenant_only,
            ),
            Tool(
                "open_review_queue",
                "Open review tasks by score: ids, score, proposed decision, blocking passes.",
                self.open_review_queue,
                tenant_limit,
                min_role="analyst",
            ),
            Tool(
                "explain_review",
                "Per-field evidence (m/u, contribution) behind one review task; no record values.",
                self.explain_review,
                {
                    "type": obj,
                    "properties": {
                        "tenant": TENANT,
                        "review_id": {"type": "integer", "minimum": 1, "maximum": 2**53},
                    },
                    "required": ["tenant", "review_id"],
                    "additionalProperties": False,
                },
                min_role="analyst",
            ),
            Tool(
                "decision_history",
                "Recent human decisions (type, ids, time); no reviewer names or rationale.",
                self.decision_history,
                tenant_limit,
                min_role="analyst",
            ),
        ]


def _engine_factory(url: str) -> Callable[[], Engine]:
    def make() -> Engine:
        if not url:
            raise LookupError("PAIRCLERK_DATABASE_URL is not set")
        from pairclerk.repository import database

        return database(url)

    return make


def build(
    env: Mapping[str, str] | None = None,
    engine_factory: Callable[[], Engine] | None = None,
) -> Runtime:
    source_env = dict(os.environ if env is None else env)
    require_enabled(source_env)  # kill switch: nothing (database, auth, model) is touched while AI is off
    from pairclerk.repository import validate_runtime_configuration

    validate_runtime_configuration()
    tenants = frozenset(
        t.strip() for t in source_env.get("PAIRCLERK_AI_TENANTS", "").split(",") if t.strip()
    )
    factory = engine_factory or _engine_factory(source_env.get("PAIRCLERK_DATABASE_URL", ""))
    spec = AdapterSpec(
        app_name="pairclerk",
        tools=MpiTools(factory, tenants).tools(),
        system_prompt=SYSTEM_PROMPT,
        how_to_apply=HOW_TO_APPLY,
        extra_sensitive_keys=(
            "external_id",
            "left_external_id",
            "right_external_id",
            "raw_payload",
            "normalized_payload",
            "reviewer",
            "rationale",
            "actor",
            "reason",
            "normalized_key",
        ),
    )
    return build_runtime(spec, source_env, backend_factory=local_only_backend)
