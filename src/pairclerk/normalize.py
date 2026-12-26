"""Non-destructive Unicode keys and reversible name interpretations.

Observed text is preserved by Person and NameObservation, not replaced by these keys.
No routine guesses culture, ethnicity, language, or whether two names are equivalent.
"""

from __future__ import annotations

import re
import unicodedata

from .config import DEFAULT_CONFIG, MatchConfig
from .identifier_quality import assess_identifier
from .models import NameObservation, NameParse, NormalizedPerson, Person


def words(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().replace("-", " ").split())


def folded(value: str) -> str:
    """Compatibility-folding key stored additionally, not a transliteration of the name."""
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", words(value))
        if not unicodedata.combining(character)
    )


def canonical(value: str) -> str:
    return " ".join(re.findall(r"\w+", folded(value), flags=re.UNICODE)).upper()


def observed_names(person: Person) -> tuple[NameObservation, ...]:
    """FHIR-HumanName-shaped use retains text, time context, and source provenance."""
    return (
        NameObservation(
            text=f"{person.given_name} {person.family_name}".strip(),
            given=(person.given_name,) if person.given_name else (),
            family=person.family_name or None,
            use="official",
            provenance=f"synthetic:{person.source}",
        ),
    )


def name_variants(
    observation: NameObservation, config: MatchConfig = DEFAULT_CONFIG
) -> tuple[NameParse, ...]:
    """Keep declared fields, every contiguous token boundary, and configurable alternatives.

    A token partition or reversal is only a parse hypothesis and cannot auto-link by itself.
    Optional suffixes/romanizations are exact explicit configuration, not morphological or
    ethnicity rules. The observation index and original tokens keep each key reversible.
    """
    given_text = " ".join(observation.given)
    given = tuple(token for token in canonical(given_text).split() if token)
    family_tokens = tuple(token for token in canonical(observation.family or "").split() if token)
    family = " ".join(family_tokens)
    tokens = (*given, *family_tokens)
    result = [
        NameParse(
            "declared", given, (family,) if family else (), observation.provenance, "FHIR-labeled"
        )
    ]
    for split in range(1, len(tokens)):
        result.append(
            NameParse(
                "token_boundary_hypothesis",
                tokens[:split],
                tokens[split:],
                observation.provenance,
                "uncertain token role; never sufficient alone",
            )
        )
    if config.enable_name_order_hypothesis and given and family:
        result.append(
            NameParse(
                "given_family_order_hypothesis",
                (family,),
                given,
                observation.provenance,
                "explicit alternative only; never sufficient alone",
            )
        )
    for suffix, replacement, label in config.name_suffixes:
        if family == canonical(suffix):
            result.append(
                NameParse(
                    "configured_suffix_hypothesis",
                    given,
                    (canonical(replacement),),
                    observation.provenance,
                    label,
                )
            )
    for source, replacement, label in config.transliteration_mappings:
        source_key, replacement_key = canonical(source), canonical(replacement)
        if family == source_key:
            result.append(
                NameParse(
                    "configured_transliteration_hypothesis",
                    given,
                    (replacement_key,),
                    observation.provenance,
                    label,
                )
            )
    return tuple(result)


def legacy_numberless_street_key(value: str) -> str:
    """Previous street key. It dropped every digit, so different house numbers collided.

    Production comparison does not use this function. Tests keep it to show that failure.
    """
    text = canonical(value)
    return " ".join(token for token in text.split() if not token.isdigit())


def parse_address(raw: str) -> tuple[str, str, str]:
    """Return house number, street key, and unit. The caller's raw string is not changed.

    A leading house token is kept separate. Later numbers stay in the street key.
    Fullwidth digits are not folded onto ASCII. Missing house numbers stay missing.
    """
    text = unicodedata.normalize("NFC", raw or "")
    upper = text.upper()
    unit = ""
    match = re.search(
        r"(?:APT|APARTMENT|UNIT|STE|SUITE|RM|ROOM|#)\s+([\w-]+)",
        upper,
        flags=re.UNICODE,
    )
    if match:
        unit = match.group(1)
        upper = f"{upper[: match.start()]} {upper[match.end() :]}"
    replacements = {
        "STREET": "ST",
        "ROAD": "RD",
        "AVENUE": "AVE",
        "DRIVE": "DR",
        "BOULEVARD": "BLVD",
        "HIGHWAY": "HWY",
        "LANE": "LN",
        "COURT": "CT",
        "NORTH": "N",
        "SOUTH": "S",
        "EAST": "E",
        "WEST": "W",
    }
    tokens = upper.replace("-", " ").split()
    house = ""
    street_tokens: list[str] = []
    for index, token in enumerate(tokens):
        house_token = re.fullmatch(rf"[0-9{chr(0xFF10)}-{chr(0xFF19)}]+[A-Z]?", token)
        if index == 0 and house_token:
            house = token
            continue
        street_tokens.append(replacements.get(token, token))
    return house, " ".join(street_tokens), unit


def normalize(
    person: Person,
    observations: tuple[NameObservation, ...] | None = None,
    config: MatchConfig = DEFAULT_CONFIG,
) -> NormalizedPerson:
    history = tuple(observations) if observations is not None else observed_names(person)
    keys = tuple(parse for observation in history for parse in name_variants(observation, config))
    declared_given = canonical(" ".join(person.given_name.split()))
    declared_family = canonical(person.family_name)
    house_number, street_key, unit = parse_address(person.address)
    assessment = assess_identifier(person)
    # Only a full, issuer-scoped, non-placeholder key is eligible for exact blocking.
    # The raw identifier on Person is unchanged.
    identifier = None
    if assessment.block_exact and assessment.normalized_key and assessment.scope_label:
        identifier = (person.tenant, assessment.scope_label, assessment.normalized_key)
    return NormalizedPerson(
        record=person,
        given_name=declared_given,
        family_name=declared_family,
        date_of_birth=person.date_of_birth,
        sex=canonical(person.sex),
        street_key=street_key,
        house_number=house_number,
        unit=unit,
        city=canonical(person.city),
        postal_code="".join(c for c in person.postal_code if c.isascii() and c.isdigit())[:5],
        identifier=identifier,
        nysiis_name=nysiis(declared_family),
        name_history=history,
        name_keys=keys,
        identifier_assessment=assessment,
    )


def name_key(value: str) -> str:
    return canonical(value)


def address_parts(value: str) -> tuple[str, str, str]:
    person = Person(record_id="address", address=value)
    normalized = normalize(person)
    return normalized.house_number, normalized.street_key, normalized.unit


def nysiis(value: str) -> str:
    """Independent optional phonetic key, not NYSIIS conformance or language inference."""
    text = "".join(c for c in value.upper() if c.isalpha())
    if not text:
        return ""
    for a, b in (
        ("MAC", "MCC"),
        ("KN", "N"),
        ("K", "C"),
        ("PH", "FF"),
        ("PF", "FF"),
        ("SCH", "SSS"),
    ):
        if text.startswith(a):
            text = b + text[len(a) :]
            break
    for a, b in (
        ("EE", "Y"),
        ("IE", "Y"),
        ("DT", "D"),
        ("RT", "D"),
        ("RD", "D"),
        ("NT", "D"),
        ("ND", "D"),
    ):
        if text.endswith(a):
            text = text[: -len(a)] + b
            break
    first, key = text[0], [text[0]]
    for i in range(1, len(text)):
        before, char = text[i - 1], text[i]
        after = text[i + 1] if i + 1 < len(text) else ""
        if char == "E" and after == "V":
            replacement = "AF"
        elif char in "AEIOU":
            replacement = "A"
        elif char == "Q":
            replacement = "G"
        elif char == "Z":
            replacement = "S"
        elif char == "M":
            replacement = "N"
        elif char == "K":
            replacement = "N" if after == "N" else "C"
        elif char == "S" and text[i + 1 : i + 3] == "CH":
            replacement = "SSS"
        elif char == "P" and after == "H":
            replacement = "F"
        elif char in "HW" and before not in "AEIOU":
            replacement = before
        elif char == "W" and before in "AEIOU":
            replacement = "A"
        elif char == "H" and (before not in "AEIOU" or after not in "AEIOU"):
            replacement = before
        else:
            replacement = char
        if replacement != key[-1]:
            key.append(replacement)
    text = "".join(key)
    if text.endswith("S") and len(text) > 1:
        text = text[:-1]
    if text.endswith("AY") and len(text) > 2:
        text = text[:-2] + "Y"
    if text.endswith("A") and len(text) > 1:
        text = text[:-1]
    return first + text[1:9]
