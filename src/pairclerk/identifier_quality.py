"""Typed identifier quality for the independent matcher.

Structural checks are quality flags. A well-formed value is not evidence that an
issuer assigned it, and it is not evidence that the record holder owns it.
Raw `Person.identifier` text is left unchanged for synthetic and legacy rows.
"""

from __future__ import annotations

import unicodedata

from .models import FieldContribution, IdentifierAssessment, NormalizedPerson, Person

# Review-only edit distance on full government identifiers stays off until a held-out
# calibration exists. Disabled means no positive credit and no new fuzzy index.
TYPO_LEVEL_ENABLED = False

GOVERNMENT_ID_TYPES = frozenset({"ssn", "passport", "driver_license"})
SSN_SYSTEM = "urn:pairclerk:namespace:us-ssn"
MIN_PATTERN_LENGTH = 5

_SSN = frozenset({"SSN", "SOCIAL", "SOCIAL_SECURITY", "SSN9", "US_SSN"})
_MRN = frozenset({"MRN", "MEDICAL_RECORD", "MEDICAL_RECORD_NUMBER"})
_PASSPORT = frozenset({"PASSPORT", "PPT"})
_DRIVER = frozenset({"DL", "DRIVER_LICENSE", "DRIVERS_LICENSE", "DRIVER_LICENCE"})
_ENTERPRISE = frozenset({"ENTERPRISE", "ENTERPRISE_ID", "EID"})
_SYNTHETIC = frozenset({"SYNTHETIC"})
_LEGACY = frozenset({"LEGACY", "LEGACY_FILE_ID", "LEGACY_PROCESS_KEY"})

# Tokens that are common sentinels. Membership is a quality flag, not a person match.
_PLACEHOLDERS = frozenset(
    {
        "0",
        "00",
        "000",
        "0000",
        "00000",
        "000000",
        "0000000",
        "00000000",
        "000000000",
        "1",
        "11",
        "111",
        "1111",
        "11111",
        "111111",
        "1111111",
        "11111111",
        "111111111",
        "9",
        "99",
        "999",
        "9999",
        "99999",
        "999999",
        "9999999",
        "99999999",
        "999999999",
        "1234",
        "12345",
        "123456",
        "1234567",
        "12345678",
        "123456789",
        "1234567890",
        "078051120",
        "219099999",
        "na",
        "n/a",
        "none",
        "null",
        "nil",
        "unknown",
        "unk",
        "test",
        "testing",
        "xxxx",
        "xxxxx",
        "xxxxxx",
        "xxx",
        "xx",
        "x",
        "placeholder",
        "temp",
        "tmp",
        "notavailable",
        "notapplicable",
        "anonymous",
        "abc",
    }
)


def _type_code(raw_type: str) -> str:
    token = raw_type.upper()
    if token in _SSN:
        return "ssn"
    if token in _MRN:
        return "mrn"
    if token in _PASSPORT:
        return "passport"
    if token in _DRIVER:
        return "driver_license"
    if token in _ENTERPRISE:
        return "enterprise_id"
    if token in _SYNTHETIC:
        return "synthetic"
    if token in _LEGACY:
        return "legacy"
    if not token:
        return "absent"
    return "other"


def _meaningful(value: str) -> str:
    """Drop format and whitespace characters without compatibility-folding scripts."""
    kept: list[str] = []
    for character in unicodedata.normalize("NFC", value):
        if unicodedata.category(character) in {"Cf", "Cc", "Zs", "Zl", "Zp"}:
            continue
        kept.append(character)
    text = "".join(kept).strip()
    if text and all(unicodedata.category(character) == "Mn" for character in text):
        return ""
    return text


def _ascii_digits(value: str) -> str:
    return "".join(character for character in value if character.isascii() and character.isdigit())


def _ssn_digit_body(value: str) -> str | None:
    digits: list[str] = []
    for character in value:
        if character.isascii() and character.isdigit():
            digits.append(character)
        elif character in "- .":
            continue
        else:
            return None
    return "".join(digits)


def _sequential_digits(value: str) -> bool:
    if len(value) < 4 or not value.isascii() or not value.isdigit():
        return False
    ascending = all(int(value[index + 1]) - int(value[index]) == 1 for index in range(len(value) - 1))
    descending = all(int(value[index]) - int(value[index + 1]) == 1 for index in range(len(value) - 1))
    return ascending or descending


def _placeholder(key: str) -> bool:
    folded = key.casefold().strip()
    compact = "".join(character for character in folded if character.isalnum())
    digits = _ascii_digits(compact)
    candidates = {folded, compact}
    if digits and digits == compact:
        candidates.add(digits)
    if candidates & _PLACEHOLDERS:
        return True
    if len(compact) >= 2 and len(set(compact)) == 1:
        return True
    return bool(digits and digits == compact and (_sequential_digits(digits) or len(set(digits)) == 1))


def _ssn_structurally_valid(digits: str) -> bool:
    """Nine-digit shape excluding known-impossible patterns. Not issuance or ownership."""
    if len(digits) != 9 or _placeholder(digits):
        return False
    area, group, serial = digits[:3], digits[3:5], digits[5:]
    if area in {"000", "666"} or area.startswith("9"):
        return False
    return not (group == "00" or serial == "0000")


def _structured(type_code: str, key: str, explicit_system: bool, ssn_valid: bool) -> bool:
    """Length is a floor, never the definition of a strong identifier."""
    if not key or len(key) < MIN_PATTERN_LENGTH or _placeholder(key):
        return False
    if type_code == "ssn":
        return ssn_valid
    has_alpha = any(character.isalpha() for character in key)
    has_digit = any(character.isascii() and character.isdigit() for character in key)
    if has_alpha and has_digit:
        return True
    return bool(explicit_system and len(key) >= 8 and (has_alpha or has_digit))


def _assessment(**kwargs: object) -> IdentifierAssessment:
    reasons = kwargs.pop("reason_codes")
    return IdentifierAssessment(
        reason_codes=tuple(sorted(reasons)),  # type: ignore[arg-type]
        authenticity_claimed=False,
        **kwargs,  # type: ignore[arg-type]
    )


def assess_identifier(person: Person) -> IdentifierAssessment:
    """Classify one identifier. Repeat calls on the same input return the same assessment."""
    raw_type = person.identifier_type.strip().upper() if person.identifier_type else ""
    type_code = _type_code(raw_type)
    explicit_system = (person.identifier_system or "").strip()
    assigner = (person.identifier_assigner or "").strip() or None
    if type_code == "ssn":
        system = SSN_SYSTEM
        scope_label = "SSN"
    elif explicit_system:
        system = explicit_system
        scope_label = f"{raw_type or type_code.upper()}@{explicit_system}"
    else:
        system = f"urn:pairclerk:namespace:{raw_type.casefold()}" if raw_type else ""
        scope_label = raw_type

    raw = person.identifier or ""
    meaningful = _meaningful(raw)
    if not meaningful:
        return _assessment(
            type_code="absent",
            system="",
            assigner=assigner,
            value_form="absent",
            quality_state="absent",
            trust_tier="non_scoring",
            block_exact=False,
            scope_label="",
            reason_codes={"absent"},
            normalized_key=None,
        )

    key = meaningful.casefold()
    ssn_digits = _ssn_digit_body(meaningful) if type_code == "ssn" else None
    ssn_valid = bool(ssn_digits) and _ssn_structurally_valid(ssn_digits or "")
    declared = person.identifier_form
    reasons: set[str] = set()
    if type_code == "ssn" and ssn_digits is not None and len(ssn_digits) == 4:
        value_form = "partial_last4"
        reasons.add("coerced_partial_not_full" if declared in {None, "full"} else "partial_not_full")
    elif declared == "partial_last4":
        value_form = "partial_last4"
        reasons.add("partial_not_full")
    elif declared == "partial_other":
        value_form = "partial_other"
        reasons.add("partial_not_full")
    elif type_code == "ssn" and not ssn_valid:
        value_form = "partial_other" if ssn_digits else "unknown"
        reasons.add("malformed_ssn")
    else:
        value_form = "full"

    if len(key) < MIN_PATTERN_LENGTH:
        reasons.add("short_token")
    if _placeholder(key) or (ssn_digits is not None and _placeholder(ssn_digits)):
        reasons.add("placeholder")
    comparison_key = ssn_digits if type_code == "ssn" and ssn_digits is not None else key
    if type_code == "ssn":
        scoped = True
    elif type_code == "mrn":
        scoped = bool(explicit_system)
        if not scoped:
            reasons.add("issuer_unscoped")
    elif raw_type or explicit_system:
        scoped = True
    else:
        scoped = False
        reasons.add("issuer_unscoped")

    pattern_ok = _structured(type_code, comparison_key or "", bool(explicit_system), ssn_valid)
    if not pattern_ok and "placeholder" not in reasons and "short_token" not in reasons:
        reasons.add("length_not_strength")
    if value_form != "full":
        reasons.add("partial_not_full")

    placeholder = "placeholder" in reasons
    partial = value_form != "full"
    strong = (
        scoped
        and not placeholder
        and not partial
        and pattern_ok
        and "malformed_ssn" not in reasons
        and "short_token" not in reasons
    )
    if placeholder:
        quality = "placeholder_suspected"
    elif partial or "malformed_ssn" in reasons or not pattern_ok:
        quality = "malformed"
    elif person.identifier_verified and strong:
        quality = "verified_external"
        reasons.add("verified_flag_not_ownership")
    else:
        quality = "structurally_valid_unverified"
    reasons.add("format_not_authenticity")
    reasons.add("not_ownership")
    return _assessment(
        type_code=type_code if type_code != "absent" else "other",
        system=system,
        assigner=assigner,
        value_form=value_form,
        quality_state=quality,
        trust_tier="medium" if strong else "non_scoring",
        block_exact=strong,
        scope_label=scope_label if strong or raw_type or explicit_system else "",
        reason_codes=reasons,
        normalized_key=comparison_key,
    )


def _quarantine_outcome(left: IdentifierAssessment, right: IdentifierAssessment) -> str:
    forms = {left.value_form, right.value_form}
    qualities = {left.quality_state, right.quality_state}
    reasons = set(left.reason_codes) | set(right.reason_codes)
    if "placeholder_suspected" in qualities or "placeholder" in reasons:
        return "placeholder_non_scoring"
    if forms & {"partial_last4", "partial_other"} or "partial_not_full" in reasons:
        return "partial_overlap"
    if "length_not_strength" in reasons or "short_token" in reasons:
        return "weak_identifier_non_scoring"
    return "non_scoring"


def _quarantine_hypothesis(outcome: str, left: IdentifierAssessment, right: IdentifierAssessment) -> str:
    reasons = set(left.reason_codes) | set(right.reason_codes)
    if outcome == "weak_identifier_non_scoring" or "short_token" in reasons:
        return "short qualified token only; cannot auto-link alone"
    return f"outcome={outcome}; zero_positive_evidence"


def identifier_contribution(left: NormalizedPerson, right: NormalizedPerson) -> FieldContribution:
    """Pair outcome. Quarantined and partial values contribute no positive weight."""
    first = left.identifier_assessment
    second = right.identifier_assessment
    if (
        first is None
        or second is None
        or first.quality_state == "absent"
        or second.quality_state == "absent"
    ):
        return FieldContribution(
            "identifier",
            "missing",
            missing=True,
            outcome="missing_neutral",
            hypothesis="outcome=missing_neutral",
        )
    quarantined = (
        first.trust_tier == "non_scoring"
        or second.trust_tier == "non_scoring"
        or first.value_form != "full"
        or second.value_form != "full"
        or not first.block_exact
        or not second.block_exact
    )
    if quarantined:
        outcome = _quarantine_outcome(first, second)
        return FieldContribution(
            "identifier",
            "partial",
            non_scoring=True,
            outcome=outcome,
            hypothesis=_quarantine_hypothesis(outcome, first, second),
        )
    if first.type_code != second.type_code or first.system != second.system or first.scope_label != second.scope_label:
        return FieldContribution(
            "identifier",
            "disagreement",
            non_scoring=True,
            outcome="namespace_mismatch",
            hypothesis="outcome=namespace_mismatch; cross-issuer values are not the same identifier",
        )
    if first.normalized_key and first.normalized_key == second.normalized_key:
        return FieldContribution(
            "identifier",
            "agreement",
            outcome="strong_agree",
            hypothesis="outcome=strong_agree; format_not_authenticity; not_ownership",
        )
    if first.type_code == "mrn" and second.type_code == "mrn":
        return FieldContribution(
            "identifier",
            "disagreement",
            outcome="mrn_difference_not_blanket_veto",
            hypothesis="outcome=mrn_difference_not_blanket_veto",
        )
    if first.type_code in GOVERNMENT_ID_TYPES and second.type_code in GOVERNMENT_ID_TYPES:
        if (
            not TYPO_LEVEL_ENABLED
            and first.normalized_key
            and second.normalized_key
            and _edit_distance(first.normalized_key, second.normalized_key) == 1
        ):
            return FieldContribution(
                "identifier",
                "partial",
                non_scoring=True,
                outcome="typo_candidate_disabled",
                hypothesis="outcome=typo_candidate_disabled; review_only_not_enabled",
            )
        return FieldContribution(
            "identifier",
            "disagreement",
            outcome="hard_disagree",
            hypothesis="outcome=hard_disagree; same_system_full_identifier",
        )
    return FieldContribution(
        "identifier",
        "disagreement",
        outcome="scoped_value_disagreement",
        hypothesis="outcome=scoped_value_disagreement",
    )


def _edit_distance(left: str, right: str) -> int:
    from .compare import edit_distance

    return edit_distance(left, right)
