import os

import sqlalchemy as sa

from .blocking import generate_candidates
from .compare import compare_pair, prior
from .models import MatchResult, NormalizedPerson

AUTO_ENV = "PAIRCLERK_SYNTHETIC_AUTO_LINK"


def evaluate_candidates(
    people: list[NormalizedPerson], config, positive_pairs: int, negative_pairs: int
):
    candidates, failures = generate_candidates(people, config.candidate_cap_per_record)
    by_id = {person.record.record_id: person for person in people}
    odds = prior(positive_pairs, negative_pairs)
    results = [compare_pair(candidates[pair], by_id, config, odds) for pair in sorted(candidates)]
    automatic_merges = _automatic([], config, failures)
    return results, failures, automatic_merges


def _automatic(results: list[MatchResult], config, failures):
    if not config.automatic_linking:
        return []
    if os.getenv(AUTO_ENV) != "I_UNDERSTAND_SYNTHETIC_ONLY":
        raise RuntimeError(
            "Automatic links also require an explicit synthetic-only environment acknowledgement."
        )
    if failures:
        raise RuntimeError("No automatic links while a blocking pass was capped or failed.")
    return []  # Baseline has no execution adapter; opt-in synthetic acknowledgements alone never authorize merges.


def review_chain_guard(
    conn, tenant: str, source_a: str, record_a: str, source_b: str, record_b: str
):
    """Require current whole-cluster review before following a prior transitive edge.

    Singleton/singleton manual review is supported. If either endpoint already has meaningful
    cluster history, the matching evidence must be regenerated over that complete cluster.
    Returns both current cluster IDs and snapshot versions, or raises before resolution.
    """
    from .repository import _locked_cluster

    left = _locked_cluster(conn, tenant, source_a, record_a)
    right = _locked_cluster(conn, tenant, source_b, record_b)
    history = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM merge_edge "
            "WHERE tenant=:tenant AND (source_cluster_id IN (:a,:b) OR destination_cluster_id IN (:a,:b))"
        ),
        {"tenant": tenant, "a": left["cluster_id"], "b": right["cluster_id"]},
    ).scalar_one()
    if history:
        raise ValueError(
            "Fresh whole-cluster re-review and new evidence are required after transitive changes"
        )
    members = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM cluster_membership "
            "WHERE tenant=:tenant AND cluster_id IN (:a,:b) AND effective"
        ),
        {"tenant": tenant, "a": left["cluster_id"], "b": right["cluster_id"]},
    ).scalar_one()
    if members != 2:
        raise ValueError("Fresh whole-cluster review is required before a non-singleton merge")
    return (left, right)
