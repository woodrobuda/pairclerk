from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations

from .models import Candidate, NormalizedPerson

PASS_NAMES = {
    "pass1_protected_id",
    "pass2_family_key_birth",
    "pass3_address",
    "pass4_unit_address_city",
}


def blocking_keys(person: NormalizedPerson) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    if person.identifier:
        tenant, kind, value = person.identifier
        keys.append(("pass1_protected_id", f"{tenant}|{kind}|{value}"))
    if person.family_name and person.record.date_of_birth:
        keys.append(
            (
                "pass2_family_key_birth",
                f"{person.record.tenant}|{person.nysiis_name}|{person.record.date_of_birth.year}|{person.record.date_of_birth.month}",
            )
        )
        if 1 <= person.record.date_of_birth.day <= 12:
            birth = person.record.date_of_birth
            low, high = sorted((birth.month, birth.day))
            keys.append(
                (
                    "pass2_family_key_birth",
                    f"{person.record.tenant}|{person.nysiis_name}|ambiguous|{birth.year}|{low:02d}|{high:02d}",
                )
            )
    house = person.house_number or "no-house"
    if person.street_key and person.postal_code:
        keys.append(
            (
                "pass3_address",
                f"{person.record.tenant}|{house}|{person.street_key}|{person.postal_code}",
            )
        )
    if person.street_key and person.city:
        keys.append(
            (
                "pass4_unit_address_city",
                f"{person.record.tenant}|{house}|{person.unit}|{person.street_key}|{person.city}",
            )
        )
    return keys


def blocking_passes() -> dict[str, str]:
    return {
        "pass1_protected_id": "Tenant-scoped issuer/type-qualified exact identifier; quarantined values are not keys",
        "pass2_family_key_birth": "Tenant, NYSIIS-inspired family key, birth year and month (captures some transpositions)",
        "pass3_address": "Tenant, house number, street and postal code",
        "pass4_unit_address_city": "Tenant, house number, unit, street and city",
        "bounded_refinement": "Birth month and given name inside an oversized block; not an unbounded pair enumeration",
        "pass5_name_token_hypothesis": "Reversible token boundary alias keys, blocked recall only",
    }


def _emit_pairs(label: str, grouped: list[NormalizedPerson], pair_labels: dict, *, refined: bool) -> int:
    emitted = 0
    for left, right in combinations(grouped, 2):
        if left.record.tenant != right.record.tenant or left.record.record_id == right.record.record_id:
            continue
        pair = tuple(sorted((left.record.record_id, right.record.record_id)))
        pair_labels.setdefault(pair, set()).add(label)
        if refined:
            pair_labels[pair].add("bounded_refinement")
        emitted += 1
    return emitted


def _refinement_key(person: NormalizedPerson) -> tuple[str, str]:
    birth = person.record.date_of_birth
    birth_key = f"{birth.year:04d}-{birth.month:02d}" if birth else "no-birth"
    given = person.given_name or "no-given"
    return birth_key, given


def _consume_block(label: str, grouped: list[NormalizedPerson], cap: int, failures: list, pair_labels: dict) -> None:
    """Emit pairs only inside groups no larger than twice the cap.

    An oversized block is partitioned by birth month and given name. Subsets that
    are still too large stay on an explicit pending-review list. Cross-bin pairs
    are not enumerated and are not described as retrieved.
    """
    limit = 2 * cap
    if len(grouped) <= limit:
        _emit_pairs(label, grouped, pair_labels, refined=False)
        return
    bins: dict[tuple[str, str], list[NormalizedPerson]] = defaultdict(list)
    for person in grouped:
        bins[_refinement_key(person)].append(person)
    emitted_pairs = 0
    emitted_people = 0
    singleton_people = 0
    pending_ids: list[str] = []
    for subset in bins.values():
        if len(subset) > limit:
            pending_ids.extend(person.record.record_id for person in subset)
            continue
        if len(subset) == 1:
            singleton_people += 1
            continue
        emitted_pairs += _emit_pairs(label, subset, pair_labels, refined=True)
        emitted_people += len(subset)
    failures.append(
        {
            "pass": label,
            "reason": "oversized_block_partitioned",
            "records_in_block": len(grouped),
            "candidate_cap": cap,
            "pair_limit": limit,
            "pairs_emitted_from_bounded_subsets": emitted_pairs,
            "people_in_emitted_subsets": emitted_people,
            "people_pending_review": len(pending_ids),
            "pending_review_external_ids": sorted(pending_ids),
            "people_not_paired_by_this_block": singleton_people,
            "coverage": "partial" if pending_ids or singleton_people else "complete_via_bounded_refinement",
            "unbounded_pairs_emitted": False,
        }
    )


def generate_candidates(
    people: list[NormalizedPerson], cap: int = 25
) -> tuple[dict[tuple[str, str], Candidate], list[dict]]:
    repeated = [
        key
        for key, count in Counter((p.record.tenant, p.record.record_id) for p in people).items()
        if count > 1
    ]
    if repeated:
        raise ValueError(
            "Candidate matching requires unique (tenant, external_id) pairs; qualify source IDs before matching."
        )
    blocks: dict[tuple[str, str], list[NormalizedPerson]] = defaultdict(list)
    for person in people:
        for label, value in blocking_keys(person):
            blocks[(label, value)].append(person)
    pair_labels: dict[tuple[str, str], set[str]] = {}
    failures: list[dict] = []
    for (label, _), grouped in sorted(blocks.items()):
        _consume_block(label, grouped, cap, failures, pair_labels)
    for person in people:
        keys = {tuple(sorted((*p.given_tokens, *p.family_tokens))) for p in person.name_keys}
        for key in keys:
            if len(key) < 2:
                continue
            blocks[
                ("pass5_name_token_hypothesis", f"{person.record.tenant}|{'|'.join(key)}")
            ].append(person)
    for (label, _), grouped in sorted(blocks.items()):
        if label != "pass5_name_token_hypothesis" or len(grouped) < 2:
            continue
        _consume_block(label, grouped, cap, failures, pair_labels)
    return {pair: Candidate(*pair, labels) for pair, labels in pair_labels.items()}, failures
