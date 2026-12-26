"""Pair diagnostics for link review. Not a calibrated probability."""

from __future__ import annotations

from .models import FieldContribution

POLICY_VERSION = "pairclerk-identifier-policy-0.1-pending-calibration"
ID_QUALITY_RULESET = "pairclerk-id-quality-0.1"
# Owner policy still pending held-out calibration. This is not an estimated likelihood threshold.
MIN_LINK_CLASSES = 2

_NAME = frozenset({"given_name", "family_name"})
_GEO = frozenset({"address", "city", "postal_code"})


def _comparison(contributions: list[FieldContribution], field: str) -> str | None:
    for contribution in contributions:
        if contribution.field == field:
            return contribution.comparison.split(":", 1)[0]
    return None


def _twin_like(contributions: list[FieldContribution]) -> bool:
    birth = _comparison(contributions, "birth_date")
    family = _comparison(contributions, "family_name")
    given = _comparison(contributions, "given_name")
    address = _comparison(contributions, "address")
    if None in {birth, family, given, address}:
        return False
    return bool(
        birth == "agreement"
        and family in {"agreement", "partial"}
        and address in {"agreement", "partial"}
        and given != "agreement"
    )


def _household(contributions: list[FieldContribution]) -> bool:
    family = _comparison(contributions, "family_name")
    given = _comparison(contributions, "given_name")
    address = _comparison(contributions, "address")
    birth = _comparison(contributions, "birth_date")
    if family != "agreement" or address != "agreement" or given == "agreement":
        return False
    return birth != "agreement"


def pair_diagnostics(contributions: list[FieldContribution]) -> dict:
    """Support counts only positive non-sex weight. Absolute conflicts are not support."""
    support = 0.0
    contradiction = 0.0
    availability: dict[str, dict[str, object]] = {}
    positive_fields: set[str] = set()
    for contribution in contributions:
        level = contribution.comparison.split(":", 1)[0]
        if contribution.missing:
            state = "missing_neutral"
        elif contribution.non_scoring:
            state = "non_scoring"
        else:
            state = "scorable"
        availability[contribution.field] = {
            "state": state,
            "level": level,
            "outcome": contribution.outcome,
        }
        if contribution.contribution is None:
            continue
        if contribution.contribution > 0 and contribution.field != "sex":
            support += contribution.contribution
            positive_fields.add(contribution.field)
        elif contribution.contribution < 0:
            contradiction += contribution.contribution
    classes: list[str] = []
    if positive_fields & _NAME:
        classes.append("name_identity")
    if "birth_date" in positive_fields:
        classes.append("dob")
    if positive_fields & _GEO:
        classes.append("geo")
    identifier = next((item for item in contributions if item.field == "identifier"), None)
    if (
        identifier is not None
        and identifier.outcome == "strong_agree"
        and identifier.contribution is not None
        and identifier.contribution > 0
    ):
        classes.append("identifier_namespace")
    hard_conflict = bool(identifier is not None and identifier.outcome == "hard_disagree")
    mrn_difference = bool(
        identifier is not None and identifier.outcome == "mrn_difference_not_blanket_veto"
    )
    classes_present = len(classes)
    return {
        "policy_version": POLICY_VERSION,
        "id_quality_ruleset": ID_QUALITY_RULESET,
        "score_scale": "uncalibrated_log_odds",
        "calibrated_probability": None,
        "support": support,
        "contradiction": contradiction,
        "positive_support_excludes_absolute_conflicts": True,
        "sex_excluded_from_support": True,
        "availability": availability,
        "independent_support_classes": classes,
        "independent_class_count": classes_present,
        "name_fields_are_one_class": True,
        "geo_fields_are_one_class": True,
        "thin_evidence": classes_present < MIN_LINK_CLASSES,
        "thin_evidence_policy": "pending_calibration_min_two_independent_classes",
        "hard_identifier_conflict": hard_conflict,
        "mrn_difference_not_blanket_veto": mrn_difference,
        "twin_like": _twin_like(contributions),
        "household_ambiguity": _household(contributions),
        "automatic_linking": False,
        "notes": [
            "Raw score is an uncalibrated sum of log(m/u) weights plus the supplied prior term.",
            "The sum is not renormalized when fields are missing, and it is not a probability.",
            "A format-valid identifier is not treated as issued or owned.",
            "Twin-like and household flags are link gates, not clinical determinations or merges.",
        ],
    }


def decide(raw: float, link_threshold: float, review_threshold: float, eligible: bool, diagnostics: dict) -> str:
    """Link labels require diverse positive support. They do not execute a merge."""
    blocked = (
        not eligible
        or diagnostics["support"] <= 0
        or diagnostics["thin_evidence"]
        or diagnostics["hard_identifier_conflict"]
        or diagnostics["twin_like"]
        or diagnostics["household_ambiguity"]
    )
    if not blocked and raw >= link_threshold:
        return "link_candidate"
    if raw >= review_threshold:
        return "review"
    return "non_match"


def public_diagnostics(diagnostics: dict | None) -> dict:
    """Drop any key that could carry an identifier value."""
    banned = {"normalized_key", "raw_value", "identifier_value", "plaintext", "identifier"}

    def walk(value: object) -> object:
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items() if key not in banned}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    if not diagnostics:
        return {}
    cleaned = walk(diagnostics)
    return cleaned if isinstance(cleaned, dict) else {}
