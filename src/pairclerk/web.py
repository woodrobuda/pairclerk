# Copyright 2026 Roy Woods
"""Tenant-scoped HTTP review console over the same semantics as ``pairclerk reviews|accept|reject``.

Clean-room, server-rendered design with no JavaScript. Reviewers sign in with a token whose SHA-256 digest
is configured in ``PAIRCLERK_UI_USERS`` (see ``pairclerk ui-user``); each reviewer is limited to listed tenants.
Accept calls :func:`pairclerk.repository.review_merge` and reject calls
:func:`pairclerk.repository.resolve_distinct`, exactly like the CLI, with the signed-in reviewer as actor and a
mandatory written rationale. No automatic linking is possible from here. See docs/WEB_UI.md.
"""
from __future__ import annotations

import json
import re

from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from . import review_console as rc
from . import webui as ui
from .repository import open_reviews, resolve_distinct, review_merge

DEFAULT_UI_PORT = 8093
TENANT_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _evidence_row(item: dict) -> list:
    outcome = item.get("outcome") or item.get("comparison") or ""
    contribution = item.get("contribution")
    if item.get("missing"):
        pill = ui.render("<span class=\"pill\">missing</span>")
    elif contribution is None or item.get("non_scoring"):
        pill = ui.render("<span class=\"pill\">non-scoring</span>")
    else:
        css = "ok" if contribution > 0 else ("bad" if contribution < 0 else "")
        pill = ui.render("<span class=\"pill {c}\">{v}</span>", c=css, v=f"{contribution:+.3f}")
    return [item.get("field", ""), item.get("comparison", ""), outcome, pill,
            "" if item.get("m_probability") is None else f"{item['m_probability']:.3f}",
            "" if item.get("u_probability") is None else f"{item['u_probability']:.3f}"]


class ReviewConsole:
    def __init__(self, engine: Engine, reviewers: list[tuple[str, rc.Reviewer]]) -> None:
        self.engine = engine
        self.reviewers = reviewers

    # -- identity -------------------------------------------------------------------------------------------
    def authenticate(self, token: str) -> ui.UIUser | None:
        reviewer = rc.authenticate(self.reviewers, token)
        if reviewer is None:
            return None
        return ui.UIUser(reviewer.actor, reviewer.role, role_order=rc.ROLES, scopes=reviewer.tenants)

    @staticmethod
    def _tenant(request: ui.Request) -> str:
        tenant = request.params["tenant"]
        # Out-of-scope tenants look exactly like missing ones (no tenant enumeration).
        if not TENANT_RE.fullmatch(tenant) or not request.user.in_scope(tenant):
            raise ui.UIError(404, "That record does not exist or is not visible to you.")
        return tenant

    @staticmethod
    def _review_id(request: ui.Request) -> int:
        value = int(request.params["review_id"])
        if value < 1:
            raise ui.UIError(404, "That record does not exist or is not visible to you.")
        return value

    # -- pages ----------------------------------------------------------------------------------------------
    def home(self, request: ui.Request) -> tuple[str, ui.Markup]:
        rows = []
        with self.engine.connect() as conn:
            for tenant in sorted(request.user.scopes or ()):
                counts = rc.review_counts(conn, tenant)
                rows.append([ui.link(f"/t/{tenant}/reviews", tenant), counts.get("open", 0), counts.get("expired", 0),
                             counts.get("merged", 0), counts.get("distinct", 0),
                             ui.link(f"/t/{tenant}/decisions", "Decision log")])
        return "Review console", ui.render(
            "<p>Candidate pairs that the matcher could not decide wait here for a human. Open a pair to compare "
            "both records side by side with the field-level evidence, then accept (merge clusters) or reject "
            "(mark distinct). The matcher never links records automatically.</p>{t}",
            t=ui.table(["Tenant", "Open", "Expired", "Merged", "Distinct", ""], rows, caption="Your tenants"))

    def queue(self, request: ui.Request) -> tuple[str, ui.Markup]:
        tenant = self._tenant(request)
        with self.engine.connect() as conn:
            rows = open_reviews(conn, tenant)
        body = ui.table(
            ["Review", "Left record", "Right record", "Raw score", "Blocking passes", "Expires (UTC)", ""],
            [[r.id, r.left_external_id, r.right_external_id, f"{r.raw_score:.3f}",
              ", ".join(r.blocking_passes or []), ui.when(r.expires_at), ui.link(f"/t/{tenant}/reviews/{r.id}", "Compare")]
             for r in rows], caption=f"Open reviews for {tenant} ({len(rows)}), highest score first")
        return f"Review queue: {tenant}", body

    def compare(self, request: ui.Request) -> tuple[str, ui.Markup]:
        tenant = self._tenant(request)
        review_id = self._review_id(request)
        with self.engine.connect() as conn:
            d = rc.review_detail(conn, tenant, review_id)
        if d is None:
            raise ui.UIError(404, "That record does not exist or is not visible to you.")
        left, right = d["sides"]["left"], d["sides"]["right"]
        summary = ui.definition_list([
            ("Review", d["id"]), ("State", "open" if d["actionable"] else (
                "expired" if d["state"] == "open" else d["state"])),
            ("Raw score", f"{d['raw_score']:.3f} (uncalibrated log-odds)"),
            ("Proposed by matcher", d["proposed_decision"]), ("Algorithm", d["algorithm_version"]),
            ("Blocking passes", ", ".join(d["blocking_passes"] or [])), ("Expires (UTC)", ui.when(d["expires_at"])),
            ("Protected identifier", {"equal": "equality index equal", "different": "equality index differs",
                                      "absent": "not comparable (absent on one or both)"}[d["identifier_equality"]]),
        ])
        rows = []
        for key, label in rc.COMPARED_FIELDS:
            a, b = left["fields"].get(key), right["fields"].get(key)
            css = "" if not a or not b else ("match" if str(a).casefold() == str(b).casefold() else "mismatch")
            rows.append(ui.render("<tr class=\"{css}\"><th scope=\"row\">{label}</th><td>{a}</td><td>{b}</td></tr>",
                                  css=css, label=label, a=a or "", b=b or ""))
        side = ui.render(
            "<h2>Side-by-side comparison</h2><div class=\"table-wrap\"><table><caption>Normalized values (identifier "
            "values are never shown)</caption><thead><tr><th scope=\"col\">Field</th><th scope=\"col\">{la}</th>"
            "<th scope=\"col\">{ra}</th></tr></thead><tbody>{rows}</tbody></table></div>",
            la=f"{left['source']}:{left['external_id']} (cluster {(left['cluster'] or {}).get('cluster_id', '-')})",
            ra=f"{right['source']}:{right['external_id']} (cluster {(right['cluster'] or {}).get('cluster_id', '-')})",
            rows=ui.join(rows))
        contributions = d["per_field_contributions"]
        if isinstance(contributions, str):
            contributions = json.loads(contributions)
        evidence = ui.table(["Field", "Comparison", "Outcome", "Contribution", "m", "u"],
                            [_evidence_row(i) for i in contributions or []],
                            caption="Field-level evidence recorded with the candidate (append-only)")
        history = ui.table(["When (UTC)", "Decision", "Reviewer", "Rationale", "Merge edge"],
                           [[ui.when(x["created_at"]), x["type"], x["actor"], x["rationale"], x["merge_edge_id"] or ""]
                            for x in d["decisions"]], caption="Decision history for this review")
        parts = [summary, side, evidence, history]
        if d["actionable"] and request.user.has("reviewer"):
            base = f"/t/{tenant}/reviews/{review_id}"
            parts.append(ui.render(
                "<h2>Decide</h2><div class=\"grid2\"><fieldset><legend>Accept: merge clusters</legend>"
                "<p>Same as <code>pairclerk accept</code>. Only two current singleton clusters can be merged; "
                "undo needs an explicit, reviewed unmerge.</p>{a}</fieldset><fieldset><legend>Reject: mark "
                "distinct</legend><p>Same as <code>pairclerk reject</code>.</p>{r}</fieldset></div>",
                a=ui.post_form(request, f"{base}/accept", ui.Markup(""), "Accept and merge", "danger",
                               confirm_reason=True, reason_label="Rationale (required)"),
                r=ui.post_form(request, f"{base}/reject", ui.Markup(""), "Reject as distinct",
                               confirm_reason=True, reason_label="Rationale (required)")))
        elif not request.user.has("reviewer"):
            parts.append(ui.render("<p class=\"alert info\">Your role is viewer: you can inspect but not decide."
                                   "</p>"))
        return f"Review {review_id} ({tenant})", ui.join(parts)

    def accept(self, request: ui.Request) -> ui.Response:
        tenant = self._tenant(request)
        review_id = self._review_id(request)
        rationale = ui.require_confirmation(request.form)
        with self.engine.begin() as conn:
            edge = review_merge(conn, tenant, review_id, request.user.actor, rationale)
        request.flash(f"Review {review_id} accepted: clusters merged (merge edge {edge}).")
        return ui.redirect(f"/t/{tenant}/reviews/{review_id}")

    def reject(self, request: ui.Request) -> ui.Response:
        tenant = self._tenant(request)
        review_id = self._review_id(request)
        rationale = ui.require_confirmation(request.form)
        with self.engine.begin() as conn:
            resolve_distinct(conn, tenant, review_id, request.user.actor, rationale)
        request.flash(f"Review {review_id} rejected: records marked distinct.")
        return ui.redirect(f"/t/{tenant}/reviews/{review_id}")

    def decisions(self, request: ui.Request) -> tuple[str, ui.Markup]:
        tenant = self._tenant(request)
        with self.engine.connect() as conn:
            rows = rc.recent_decisions(conn, tenant)
        return f"Decision log: {tenant}", ui.table(
            ["Decision", "When (UTC)", "Type", "Reviewer", "Rationale", "Review", "Merge edge"],
            [[r["id"], ui.when(r["created_at"]), r["type"], r["actor"], r["rationale"],
              ui.link(f"/t/{tenant}/reviews/{r['review_id']}", r["review_id"]) if r["review_id"] else "",
              r["merge_edge_id"] or ""] for r in rows],
            caption="Append-only decision history (most recent 200)")


def create_ui(engine: Engine, reviewers: list[tuple[str, rc.Reviewer]] | None = None) -> ui.UIApp:
    console = ReviewConsole(engine, rc.load_reviewers() if reviewers is None else reviewers)
    if not console.reviewers:
        raise ValueError(f"No reviewers configured: set {rc.USERS_ENV} or {rc.USERS_FILE_ENV} (see pairclerk ui-user)")
    tenant = r"(?P<tenant>[A-Za-z0-9._-]{1,128})"
    review = rf"/t/{tenant}/reviews/(?P<review_id>[0-9]{{1,12}})"
    return ui.UIApp(
        title="pairclerk review console",
        authenticate=console.authenticate,
        pages=(
            ui.page("GET", r"/", "viewer", console.home, "home"),
            ui.page("GET", rf"/t/{tenant}/reviews", "viewer", console.queue, "queue"),
            ui.page("GET", review, "viewer", console.compare, "compare"),
            ui.page("POST", rf"{review}/accept", "reviewer", console.accept, "accept"),
            ui.page("POST", rf"{review}/reject", "reviewer", console.reject, "reject"),
            ui.page("GET", rf"/t/{tenant}/decisions", "viewer", console.decisions, "decisions"),
        ),
        nav=(("/", "Tenants", "viewer"),),
        banner="Synthetic data only. Research and non-clinical use only. No automatic linking.",
        login_help="Sign in with the reviewer token your operator issued with 'pairclerk ui-user'.",
        error_map=((IntegrityError, 409), (ValueError, 400)),
    )
