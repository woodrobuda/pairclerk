from __future__ import annotations

import random
from datetime import date

from .models import Person, SyntheticDataset

FIRST = [
    "James",
    "Mary",
    "Robert",
    "Patricia",
    "Michael",
    "Linda",
    "William",
    "Elizabeth",
    "David",
    "Barbara",
    "Thomas",
    "Jessica",
    "Christopher",
    "Ashley",
    "Joseph",
    "Amanda",
]
LAST = [
    "Smith",
    "Johnson",
    "Williams",
    "Brown",
    "Jones",
    "Miller",
    "Davis",
    "Wilson",
    "Anderson",
    "Taylor",
    "Thomas",
    "Jackson",
    "White",
    "Harris",
    "Martin",
    "Thompson",
]
NICK = {
    "James": "Jim",
    "Robert": "Bob",
    "William": "Bill",
    "Elizabeth": "Liz",
    "David": "Dave",
    "Thomas": "Tom",
    "Christopher": "Chris",
    "Joseph": "Joe",
}


def _pair(a: str, b: str) -> tuple[str, str]:
    return tuple(sorted((a, b)))


def _label(labels: dict, a: str, b: str, value: bool) -> None:
    pair = _pair(a, b)
    if pair not in labels:
        labels[pair] = value


def _typo(value: str, rng: random.Random) -> str:
    if len(value) < 4:
        return value
    i = rng.randrange(1, len(value) - 1)
    if rng.random() < 0.5:
        return value[:i] + value[i + 1 :]
    return value[:i] + value[i + 1] + value[i] + value[i + 2 :]


def generate(
    seed: int = 20261106, households: int = 120, tenant: str = "synthetic-eval"
) -> SyntheticDataset:
    """Fixed-seed, entirely manufactured demographics and explicit gold pair labels."""
    rng = random.Random(seed)
    people: list[Person] = []
    labels: dict[tuple[str, str], bool] = {}
    groups: list[list[str]] = []
    for index in range(households):
        family = rng.choice(LAST)
        address_number = 100 + index * 3
        address = f"{address_number} Cypress Road"
        city = "Exampleton"
        dob = date(1935 + index % 55, 1 + index % 12, 1 + index % 24)
        twin = index % 6 == 0
        given = rng.choice(FIRST)
        prefix = f"s{seed:08x}-{index:05d}"
        record_id, variant_id = f"{prefix}-a", f"{prefix}-b"
        common = dict(
            tenant=tenant,
            family_name=family,
            date_of_birth=dob,
            sex="F" if index % 2 else "M",
            address=address,
            city=city,
            region="ZZ",
            postal_code=f"{10000 + index:05d}",
        )
        base = Person(
            record_id=record_id,
            source="seeded-synthetic",
            given_name=given,
            identifier_type="SYNTHETIC",
            identifier=f"SYN-{index:05d}",
            scenario="typo_mutation" if index % 8 in (0, 4, 6) else "mutation",
            **common,
        )
        variant = base.model_copy(
            update={
                "record_id": variant_id,
                "source": "seeded-synthetic-variant",
                "identifier": None,
            }
        )
        mode = index % 8
        if mode in (0, 4, 6):
            variant = variant.model_copy(update={"family_name": _typo(family, rng)})
        if mode in (1, 5):
            variant = variant.model_copy(
                update={"given_name": NICK.get(given, given), "scenario": "nickname_mutation"}
            )
        if mode == 2:
            transposed_dob = date(dob.year, min(dob.day, 12), min(dob.month, 12))
            variant = variant.model_copy(
                update={"date_of_birth": transposed_dob, "scenario": "transposed_date"}
            )
        if mode == 3:
            variant = variant.model_copy(
                update={"postal_code": "", "address": "", "scenario": "missing_address"}
            )
        if mode == 7:
            variant = variant.model_copy(
                update={"date_of_birth": None, "sex": "", "scenario": "missing_date_sex"}
            )
        if mode == 4:
            variant = variant.model_copy(
                update={"given_name": _typo(given, rng), "scenario": "typo_mutation"}
            )
        people.extend((base, variant))
        groups.append([record_id, variant_id])
        _label(labels, record_id, variant_id, True)
        members = [record_id, variant_id]
        if twin:
            sibling_id, sibling_variant_id = f"{prefix}-ta", f"{prefix}-tb"
            sibling = base.model_copy(
                update={
                    "record_id": sibling_id,
                    "given_name": NICK.get(given, "Alex"),
                    "identifier": f"SYN-{index:05d}-T",
                    "scenario": "twin",
                }
            )
            sibling_variant = sibling.model_copy(
                update={
                    "record_id": sibling_variant_id,
                    "identifier": None,
                    "family_name": _typo(family, rng),
                    "scenario": "twin",
                }
            )
            people.extend((sibling, sibling_variant))
            groups.append([sibling_id, sibling_variant_id])
            _label(labels, sibling_id, sibling_variant_id, True)
            # Same birth date and address do not establish identity; explicitly label twins distinct.
            for ids in (
                (record_id, sibling_id),
                (record_id, sibling_variant_id),
                (variant_id, sibling_id),
                (variant_id, sibling_variant_id),
            ):
                _label(labels, *ids, False)
            members.extend([sibling_id, sibling_variant_id])
        # A repeated-name unrelated control on the same street tests household leakage.
        control_id = f"{prefix}-household"
        control = Person(
            record_id=control_id,
            source="distinct-household",
            given_name=family,
            family_name=family,
            date_of_birth=None,
            address=address,
            city=city,
            region="ZZ",
            postal_code=f"{10000 + index:05d}",
            scenario="unrelated_household",
            tenant=tenant,
        )
        people.append(control)
        groups.append([control_id])
        for member in members:
            _label(labels, member, control_id, False)
        previous = people[index - 2].record_id if index >= 3 else None
        if previous:
            _label(labels, record_id, previous, False)
            _label(labels, variant_id, previous, False)
        if index % 3 == 0:
            _label(labels, variant_id, f"s{seed:08x}-{(index + 1) % households:05d}-a", False)
    return SyntheticDataset(people, labels, groups)


def generate_name_patterns(seed: int = 20261107, copies: int = 12) -> SyntheticDataset:
    """Truth derives from manufactured identity intent, not name prototype labels."""
    _ = random.Random(seed)  # Deterministic shape generation; expansion may use this seed.
    shapes = [
        ("unicode_forms", ("María", "De León"), ("Maria", "De-Leon"), True),
        ("token_boundary_hypothesis", ("María", "De León"), ("María De", "León"), True),
        ("order_hypothesis", ("Anne", "Morgan"), ("Morgan", "Anne"), True),
        ("alias_history", ("Elizabeth", "Martin"), ("Liz", "Martin"), True),
        ("unrelated_name_control", ("Sam", "Patel"), ("Taylor", "Patel"), False),
        ("distinct_shared_token_control", ("María", "De León"), ("María", "Lopez"), False),
    ]
    people, labels, groups = [], {}, []
    for i in range(copies):
        for pattern, left, right, truth in shapes:
            key = f"pattern-{seed}-{i}-{pattern}"
            base = {
                k: v
                for k, v in {
                    "source": "manufactured-name-test",
                    "scenario": pattern,
                    "date_of_birth": date(1950 + i, 5, 2),
                    "address": f"{i} Test Road",
                    "city": "Example",
                    "postal_code": str(10000 + i),
                    "tenant": "pattern-eval",
                    "region": "ZZ",
                }.items()
            }
            a = Person(record_id=key + "-a", given_name=left[0], family_name=left[1], **base)
            b = Person(record_id=key + "-b", given_name=right[0], family_name=right[1], **base)
            people += [a, b]
            labels[tuple(sorted((a.record_id, b.record_id)))] = truth
            groups.append([a.record_id, b.record_id] if truth else [a.record_id])
            if not truth:
                groups.append([b.record_id])
            # Generated negative pairs deliberately include near-name controls, not only easy random pairs.
            if truth:
                negative = Person(
                    record_id=key + "-distinct",
                    given_name=right[0],
                    family_name="Unrelated",
                    source="distinct-control",
                    tenant="pattern-eval",
                    scenario="distinct_shared_token_control",
                    date_of_birth=date(2001 + i, 2, 2),
                    city="Elsewhere",
                    address="Z Road",
                    postal_code="99999",
                )
                people.append(negative)
                groups.append([negative.record_id])
                labels[tuple(sorted((a.record_id, negative.record_id)))] = False
                labels[tuple(sorted((b.record_id, negative.record_id)))] = False
    return SyntheticDataset(people, labels, groups)
