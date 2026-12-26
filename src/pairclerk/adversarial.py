"""Targeted synthetic cases. Separate from the seeded household generator and legacy files.

Labels are manufactured ground truth for this fixture only. Legacy archive labels
are not read and are not truth.
"""

from __future__ import annotations

from datetime import date

from .models import Person

ADVERSARIAL_SEED = 20261107
ADVERSARIAL_TENANT = "adversarial-fixture-v1"
ADVERSARIAL_SOURCE = "adversarial-fixture-v1"
CAP_FILLERS = 58


def _person(suffix: str, scenario: str, **kwargs: object) -> Person:
    values: dict[str, object] = {
        "record_id": f"adv-{ADVERSARIAL_SEED}-{suffix}",
        "tenant": ADVERSARIAL_TENANT,
        "source": ADVERSARIAL_SOURCE,
        "scenario": scenario,
    }
    values.update(kwargs)
    return Person(**values)  # type: ignore[arg-type]


def _pair(left: Person, right: Person) -> tuple[str, str]:
    return tuple(sorted((left.record_id, right.record_id)))


def generate_adversarial() -> tuple[list[Person], dict[tuple[str, str], bool], dict[str, tuple[str, str]]]:
    """Return people, gold labels, and case name to pair id.

    The blocking-cap pair shares only an oversized address block. Other passes
    do not retrieve it. That absence is a candidate-generator miss, not an
    all-pair scoring result.
    """
    people: list[Person] = []
    labels: dict[tuple[str, str], bool] = {}
    cases: dict[str, tuple[str, str]] = {}

    def add(name: str, left: Person, right: Person, gold: bool) -> None:
        people.extend((left, right))
        pair = _pair(left, right)
        labels[pair] = gold
        cases[name] = pair

    add(
        "twin",
        _person(
            "twin-a",
            "twin",
            given_name="William",
            family_name="Hart",
            date_of_birth=date(1990, 3, 3),
            address="10 Twin Lane",
            city="Exampleton",
            postal_code="20010",
            identifier="SYN-TWIN-0001",
            identifier_type="SYNTHETIC",
        ),
        _person(
            "twin-b",
            "twin",
            given_name="Wallace",
            family_name="Hart",
            date_of_birth=date(1990, 3, 3),
            address="10 Twin Lane",
            city="Exampleton",
            postal_code="20010",
            identifier="SYN-TWIN-0002",
            identifier_type="SYNTHETIC",
        ),
        False,
    )
    add(
        "household",
        _person(
            "house-a",
            "household",
            given_name="Mina",
            family_name="Hart",
            address="11 Twin Lane",
            city="Exampleton",
            postal_code="20011",
        ),
        _person(
            "house-b",
            "household",
            given_name="Omar",
            family_name="Hart",
            address="11 Twin Lane",
            city="Exampleton",
            postal_code="20011",
        ),
        False,
    )
    add(
        "multilingual_true",
        _person(
            "cjk-a",
            "multilingual_true",
            given_name="李",
            family_name="伟",
            date_of_birth=date(1984, 8, 8),
            address="12 East Road",
            city="Exampleton",
            postal_code="20012",
        ),
        _person(
            "cjk-b",
            "multilingual_true",
            given_name="李",
            family_name="伟",
            date_of_birth=date(1984, 8, 8),
            address="12 East Road",
            city="Exampleton",
            postal_code="20012",
        ),
        True,
    )
    add(
        "multilingual_distinct",
        _person(
            "cjk-c",
            "multilingual_distinct",
            given_name="李",
            family_name="伟",
            date_of_birth=date(1984, 8, 9),
            address="13 East Road",
            city="Exampleton",
            postal_code="20013",
        ),
        _person(
            "cjk-d",
            "multilingual_distinct",
            given_name="王",
            family_name="伟",
            date_of_birth=date(1984, 8, 9),
            address="14 East Road",
            city="Exampleton",
            postal_code="20014",
        ),
        False,
    )
    add(
        "weak_identifier",
        _person(
            "weak-a",
            "weak_identifier",
            given_name="Nora",
            family_name="Quinn",
            identifier="1",
            identifier_type="SSN",
        ),
        _person(
            "weak-b",
            "weak_identifier",
            given_name="Ida",
            family_name="Walsh",
            identifier="1",
            identifier_type="SSN",
        ),
        False,
    )
    add(
        "partial_identifier",
        _person(
            "partial-a",
            "partial_identifier",
            given_name="Helen",
            family_name="Cho",
            identifier="4821",
            identifier_type="SSN",
            identifier_form="full",
        ),
        _person(
            "partial-b",
            "partial_identifier",
            given_name="Ruth",
            family_name="Cho",
            identifier="4821",
            identifier_type="SSN",
            identifier_form="partial_last4",
        ),
        False,
    )
    add(
        "missing_identifier",
        _person(
            "missing-a",
            "missing_identifier",
            given_name="Elena",
            family_name="Varga",
            date_of_birth=date(1977, 7, 7),
            address="15 South Road",
            city="Exampleton",
            postal_code="20015",
        ),
        _person(
            "missing-b",
            "missing_identifier",
            given_name="Elena",
            family_name="Varga",
            date_of_birth=date(1977, 7, 7),
            address="15 South Road",
            city="Exampleton",
            postal_code="20015",
        ),
        True,
    )
    add(
        "colliding_identifier",
        _person(
            "collide-a",
            "colliding_identifier",
            given_name="Sam",
            family_name="Ito",
            identifier="MRN-10001",
            identifier_type="MRN",
            identifier_system="https://a.example/mrn",
        ),
        _person(
            "collide-b",
            "colliding_identifier",
            given_name="Leah",
            family_name="Ito",
            identifier="MRN-10001",
            identifier_type="MRN",
            identifier_system="https://b.example/mrn",
        ),
        False,
    )
    add(
        "conflicting_identifier",
        _person(
            "conflict-a",
            "conflicting_identifier",
            given_name="Maya",
            family_name="Ng",
            date_of_birth=date(1966, 6, 6),
            address="16 West Road",
            city="Exampleton",
            postal_code="20016",
            identifier="412-33-4455",
            identifier_type="SSN",
        ),
        _person(
            "conflict-b",
            "conflicting_identifier",
            given_name="Maya",
            family_name="Ng",
            date_of_birth=date(1966, 6, 6),
            address="16 West Road",
            city="Exampleton",
            postal_code="20016",
            identifier="400-22-4455",
            identifier_type="SSN",
        ),
        False,
    )
    cap_left = _person(
        "cap-a",
        "blocking_cap_true_pair",
        given_name="Alex",
        date_of_birth=date(1970, 1, 15),
        address="1 Shared Road",
        city="Capville",
    )
    cap_right = _person(
        "cap-b",
        "blocking_cap_true_pair",
        given_name="Alex",
        date_of_birth=date(1970, 1, 15),
        address="1 Shared Road",
        city="Capville",
    )
    add("blocking_cap_true_pair", cap_left, cap_right, True)
    for index in range(CAP_FILLERS):
        people.append(
            _person(
                f"cap-f{index:02d}",
                "blocking_cap_filler",
                given_name=f"Given{index}",
                family_name=f"Family{index}",
                address="1 Shared Road",
                city="Capville",
            )
        )
    overflow_left = _person(
        "overflow-a",
        "blocking_overflow_unpartitioned",
        given_name="Same",
        date_of_birth=date(1971, 2, 2),
        address="2 Shared Road",
        city="Capville",
    )
    overflow_right = _person(
        "overflow-b",
        "blocking_overflow_unpartitioned",
        given_name="Same",
        date_of_birth=date(1971, 2, 2),
        address="2 Shared Road",
        city="Capville",
    )
    add("blocking_overflow_unpartitioned", overflow_left, overflow_right, True)
    for index in range(CAP_FILLERS):
        people.append(
            _person(
                f"overflow-f{index:02d}",
                "blocking_overflow_filler",
                given_name="Same",
                date_of_birth=date(1971, 2, 2),
                address="2 Shared Road",
                city="Capville",
            )
        )
    return people, labels, cases
