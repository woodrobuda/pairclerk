# Copyright 2026 Roy Woods
"""pairclerk AI adapter: read-only, tenant allow-list, local-model-only backend. Synthetic data only."""

import json

import pytest
import sqlalchemy as sa

from pairclerk.ai.__main__ import main as ai_main
from pairclerk.ai.adapter import MpiTools, build, local_only_backend
from pairclerk.ai.killswitch import EXIT_DISABLED, AIDisabledError
from pairclerk.ai.tools import Principal, ToolError
from pairclerk.config import ALGORITHM_VERSION
from pairclerk.models import FieldContribution, MatchResult, Person
from pairclerk.repository import ingest_person, persist_match_run, resolve_distinct

ANALYST = Principal("analyst-1", "analyst", "test")
VIEWER = Principal("viewer-1", "viewer", "test")


@pytest.fixture(autouse=True)
def _ai_enabled(monkeypatch):
    """These tests exercise the enabled layer; the disabled default is tested below."""
    monkeypatch.setenv("REPO_AI_ENABLED", "1")
    monkeypatch.delenv("REPO_AI_DISABLED", raising=False)


def _no_engine():
    raise AssertionError("no database expected")


def test_configuration_tool_and_tenant_allow_list(tmp_path):
    reg = build({"REPO_AI_ENABLED": "1", "PAIRCLERK_AI_TENANTS": "experiment"}, engine_factory=_no_engine).registry
    cfg = reg.call(VIEWER, "matcher_configuration", {})
    assert cfg["automatic_linking"] is False and cfg["score_scale"] == "uncalibrated_log_odds"
    assert cfg["tenants_enabled_for_ai"] == ["experiment"]
    with pytest.raises(ToolError):
        reg.call(VIEWER, "review_overview", {"tenant": "other"})  # not allow-listed, no DB touched
    with pytest.raises(ToolError, match="analyst"):
        reg.call(VIEWER, "explain_review", {"tenant": "experiment", "review_id": 1})
    no_db = build({"REPO_AI_ENABLED": "1", "PAIRCLERK_AI_TENANTS": "experiment"}).registry
    with pytest.raises(ToolError):
        no_db.call(
            VIEWER, "review_overview", {"tenant": "experiment"}
        )  # PAIRCLERK_DATABASE_URL unset


def test_backend_is_local_only():
    assert local_only_backend({}) is None
    local = {
        "REPO_AI_ENABLED": "1",
        "REPO_AI_BASE_URL": "http://127.0.0.1:11434/v1",
        "REPO_AI_MODEL": "m",
    }
    assert local_only_backend(local) is not None
    for bad in (
        {**local, "REPO_AI_BASE_URL": "https://api.example.com/v1"},
        {**local, "REPO_AI_BASE_URL": "http://192.168.1.20:8000/v1"},
        {**local, "REPO_AI_ALLOW_REMOTE_BACKEND": "1"},
    ):
        with pytest.raises(ValueError, match="local"):
            local_only_backend(bad)


def test_matcher_safety_configuration_still_applies(monkeypatch):
    monkeypatch.setenv("PAIRCLERK_AUTOMATIC_LINKING", "1")
    with pytest.raises(ValueError, match="Automatic linking"):
        build({"REPO_AI_ENABLED": "1"})


def test_entry_point_lists_tools(capsys):
    assert ai_main(["tools"]) == 0
    names = [json.loads(line)["name"] for line in capsys.readouterr().out.splitlines()]
    assert {"matcher_configuration", "explain_review", "decision_history"} <= set(names)


def _seed(engine):
    contributions = [
        FieldContribution("birth_date", "agreement", 0.9, 0.01, 6.49),
        FieldContribution("family_name", "distance_1", 0.2, 0.02, 3.32),
        FieldContribution("identifier", "missing", missing=True),
    ]
    result = MatchResult(
        "rec-left-7731",
        "rec-right-9902",
        ["pass2_family_key_birth"],
        9.81,
        "link_candidate",
        contributions,
        ALGORITHM_VERSION,
        left_source="alpha",
        right_source="beta",
    )
    other = MatchResult(
        "rec-a",
        "rec-b",
        ["pass3_address"],
        1.5,
        "review",
        [],
        ALGORITHM_VERSION,
        left_source="alpha",
        right_source="beta",
    )
    with engine.begin() as conn:
        for rid, source, last in (
            ("rec-left-7731", "alpha", "Quintero"),
            ("rec-right-9902", "beta", "Quinteros"),
            ("rec-a", "alpha", "Smith"),
            ("rec-b", "beta", "Smyth"),
        ):
            ingest_person(
                conn,
                Person(record_id=rid, given_name="Avery", family_name=last).model_copy(
                    update={"source": source}
                ),
            )
        persist_match_run(conn, "experiment", [result, other], candidate_count=2)
        reviews = conn.execute(sa.text("SELECT id FROM review_task ORDER BY id")).scalars().all()
        resolve_distinct(conn, "experiment", reviews[1], "reviewer-dana", "Different households")
    return reviews


def test_tools_on_postgres_are_read_only_and_identifier_free(fresh_db):
    reviews = _seed(fresh_db)
    tools = MpiTools(lambda: fresh_db, frozenset({"experiment"}))
    reg = build({"REPO_AI_ENABLED": "1", "PAIRCLERK_AI_TENANTS": "experiment"}, engine_factory=lambda: fresh_db).registry
    with fresh_db.connect() as conn:
        before = conn.execute(sa.text("SELECT COUNT(*) FROM decision")).scalar_one()
    overview = reg.call(VIEWER, "review_overview", {"tenant": "experiment"})
    assert overview["reviews_by_state"] == {"open": 1, "distinct": 1}
    assert overview["auto_linked_total"] == 0 and overview["match_runs"] == 1
    queue = reg.call(ANALYST, "open_review_queue", {"tenant": "experiment"})
    assert [q["review_id"] for q in queue] == [reviews[0]]
    explained = reg.call(
        ANALYST, "explain_review", {"tenant": "experiment", "review_id": reviews[0]}
    )
    assert explained["proposed_decision"] == "link_candidate"
    assert explained["automatic_linking_enabled"] is False
    assert [f["field"] for f in explained["per_field_contributions"]] == [
        "birth_date",
        "family_name",
        "identifier",
    ]
    history = reg.call(ANALYST, "decision_history", {"tenant": "experiment"})
    assert history[0]["type"] == "distinct"
    blob = json.dumps([overview, queue, explained, history])
    for secret in (
        "rec-left-7731",
        "rec-right-9902",
        "Quintero",
        "Avery",
        "reviewer-dana",
        "households",
    ):
        assert secret not in blob
    with pytest.raises(ToolError):
        reg.call(ANALYST, "explain_review", {"tenant": "experiment", "review_id": 10**9})
    with pytest.raises(LookupError), tools._read("experiment") as conn:
        conn.execute(
            sa.text(
                "INSERT INTO decision(tenant,type,actor,rationale) VALUES ('x','distinct','a','b')"
            )
        )
    with fresh_db.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM decision")).scalar_one() == before


@pytest.mark.parametrize(
    "env",
    [
        {},
        {
            "REPO_AI_ENABLED": "1",
            "REPO_AI_DISABLED": "1",
            "REPO_AI_BASE_URL": "http://127.0.0.1:11434/v1",
            "REPO_AI_MODEL": "m",
        },
    ],
)
def test_kill_switch_stops_adapter_before_database(monkeypatch, capsys, env):
    with pytest.raises(AIDisabledError):
        build({**env, "PAIRCLERK_AI_TENANTS": "experiment"}, engine_factory=_no_engine)
    monkeypatch.delenv("REPO_AI_ENABLED")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for argv in (["mcp"], ["web"], ["tools"]):
        assert ai_main(argv) == EXIT_DISABLED
    assert "AI access is disabled" in capsys.readouterr().err
