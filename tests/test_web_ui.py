# Copyright 2026 Roy Woods
"""Tenant-scoped HTTP review console: pages, CLI-equivalent decisions, role/tenant isolation (synthetic)."""
from __future__ import annotations

import importlib
import sys

import pytest
import sqlalchemy as sa

from pairclerk import review_console as rc
from pairclerk.repository import ingest_person, open_reviews, persist_match_run
from pairclerk.web import create_ui
from pairclerk.webui import build_ui_server
from tests.test_database import person, result
from tests.uiclient import UIClient, start


def _users():
    entries, tokens = [], {}
    for actor, role, tenants in (("rev-ada", "reviewer", ["experiment"]), ("view-bo", "viewer", ["experiment"]),
                                 ("rev-other", "reviewer", ["other"])):
        token, entry = rc.new_user_entry(actor, role, tenants)
        entries.append(entry)
        tokens[actor] = token
    return rc.load_reviewers(",".join(entries)), tokens


def test_reviewer_entries_parse_and_authenticate():
    reviewers, tokens = _users()
    who = rc.authenticate(reviewers, tokens["rev-ada"])
    assert who and who.actor == "rev-ada" and who.role == "reviewer" and who.tenants == {"experiment"}
    assert rc.authenticate(reviewers, "wrong") is None
    for bad in ("x:admin:experiment:" + "0" * 64, "x:viewer:exp eriment:" + "0" * 64, "x:viewer:t:abc"):
        with pytest.raises(ValueError):
            rc.load_reviewers(bad)
    with pytest.raises(ValueError):
        rc.new_user_entry("bad actor", "viewer", ["experiment"])


def test_console_refuses_to_start_without_reviewers():
    with pytest.raises(ValueError, match="No reviewers"):
        create_ui(None, [])


def _pair(conn, tenant, left, right):
    a = person(left).model_copy(update={"source": "alpha", "tenant": tenant})
    b = person(right, last="Smyth").model_copy(update={"source": "beta", "tenant": tenant})
    ingest_person(conn, a)
    ingest_person(conn, b)
    persist_match_run(conn, tenant, [result(left, right)], candidate_count=1)
    return open_reviews(conn, tenant)[0].id


@pytest.fixture()
def env(fresh_db):
    with fresh_db.begin() as conn:
        mine = _pair(conn, "experiment", "a", "b")
        theirs = _pair(conn, "other", "c", "d")
        second = _pair(conn, "experiment", "e", "f")
    reviewers, tokens = _users()
    server = start(build_ui_server(create_ui(fresh_db, reviewers), "127.0.0.1", 0))
    yield {"c": UIClient(server), "t": tokens, "db": fresh_db, "mine": mine, "theirs": theirs, "second": second}
    server.shutdown()
    server.server_close()


def _state(db, review_id):
    with db.connect() as conn:
        return conn.execute(sa.text("SELECT state FROM review_task WHERE id=:i"), {"i": review_id}).scalar_one()


def test_home_lists_only_scoped_tenants(env):
    c = env["c"]
    c.login(env["t"]["rev-ada"])
    status, text, _ = c.get("/")
    assert status == 200 and "/t/experiment/reviews" in text and "/t/other/" not in text


def test_queue_and_side_by_side_compare(env):
    c = env["c"]
    c.login(env["t"]["view-bo"])
    _, text, _ = c.get("/t/experiment/reviews")
    assert f"/t/experiment/reviews/{env['mine']}" in text and "Open reviews for experiment (2)" in text
    status, text, _ = c.get(f"/t/experiment/reviews/{env['mine']}")
    assert status == 200 and "Side-by-side comparison" in text and "alpha:a" in text and "beta:b" in text
    assert "Field-level evidence" in text and "pass2_family_key_birth" in text
    assert "viewer" in text and "/accept" not in text and "/reject" not in text


def test_other_tenant_is_invisible(env):
    c = env["c"]
    c.login(env["t"]["rev-ada"])
    assert c.get("/t/other/reviews")[0] == 404
    assert c.get(f"/t/other/reviews/{env['theirs']}")[0] == 404
    assert c.get(f"/t/experiment/reviews/{env['theirs']}")[0] == 404  # id from another tenant
    page = f"/t/experiment/reviews/{env['mine']}"
    for path in (f"/t/other/reviews/{env['theirs']}/accept", f"/t/experiment/reviews/{env['theirs']}/accept",
                 f"/t/other/reviews/{env['theirs']}/reject"):
        assert c.post(path, {"confirm": "yes", "reason": "x"}, csrf_from=page)[0] in (400, 404)
    assert _state(env["db"], env["theirs"]) == "open"
    assert c.get("/t/other/decisions")[0] == 404


def test_viewer_cannot_decide(env):
    c = env["c"]
    c.login(env["t"]["view-bo"])
    page = f"/t/experiment/reviews/{env['mine']}"
    assert c.post(f"{page}/accept", {"confirm": "yes", "reason": "x"}, csrf_from=page)[0] == 403
    assert c.post(f"{page}/reject", {"confirm": "yes", "reason": "x"}, csrf_from=page)[0] == 403
    assert _state(env["db"], env["mine"]) == "open"


def test_accept_requires_confirmation_and_merges_like_cli(env):
    c = env["c"]
    c.login(env["t"]["rev-ada"])
    page = f"/t/experiment/reviews/{env['mine']}"
    assert c.post(f"{page}/accept", {"reason": "same"}, csrf_from=page)[0] == 400
    assert c.post(f"{page}/accept", {"confirm": "yes", "reason": ""}, csrf_from=page)[0] == 400
    assert _state(env["db"], env["mine"]) == "open"
    status, _, headers = c.post(f"{page}/accept", {"confirm": "yes", "reason": "Same DOB, near name",
                                                   "reviewer": "spoofed"}, csrf_from=page)
    assert status == 303 and headers["Location"] == page
    assert _state(env["db"], env["mine"]) == "merged"
    with env["db"].connect() as conn:
        row = conn.execute(sa.text("SELECT type,actor,rationale FROM decision WHERE review_id=:i"),
                           {"i": env["mine"]}).one()
    assert tuple(row) == ("link", "rev-ada", "Same DOB, near name")  # actor from session, not the form
    _, text, _ = c.get(page)
    assert "merged" in text and "Same DOB, near name" in text and "/accept" not in text
    assert c.post(f"{page}/reject", {"confirm": "yes", "reason": "again"}, csrf_from="/")[0] == 400


def test_reject_marks_distinct_and_appears_in_log(env):
    c = env["c"]
    c.login(env["t"]["rev-ada"])
    page = f"/t/experiment/reviews/{env['second']}"
    assert c.post(f"{page}/reject", {"confirm": "yes", "reason": "Different <b>people</b>"},
                  csrf_from=page)[0] == 303
    assert _state(env["db"], env["second"]) == "distinct"
    _, text, _ = c.get("/t/experiment/decisions")
    assert "Different &lt;b&gt;people&lt;/b&gt;" in text and "<b>people</b>" not in text


def test_unknown_review_404(env):
    c = env["c"]
    c.login(env["t"]["rev-ada"])
    assert c.get("/t/experiment/reviews/999999")[0] == 404


def test_ui_works_with_ai_disabled_and_never_imports_ai(env, monkeypatch):
    monkeypatch.setenv("REPO_AI_DISABLED", "1")
    for name in [m for m in sys.modules if m.startswith("pairclerk.ai")]:
        monkeypatch.delitem(sys.modules, name)
    importlib.reload(importlib.import_module("pairclerk.web"))
    env["c"].login(env["t"]["view-bo"])
    assert env["c"].get("/t/experiment/reviews")[0] == 200
    assert not any(m.startswith("pairclerk.ai") for m in sys.modules)
