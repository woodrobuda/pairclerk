from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NameObservation(BaseModel):
    """FHIR HumanName(core/use)-shaped, verbatim, source-qualified observation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(max_length=1024)
    given: tuple[str, ...] = ()
    family: str | None = Field(default=None, max_length=512)
    use: Literal["official", "usual", "nickname", "maiden", "old", "anonymous"] | None = "usual"
    period_start: date | None = None
    period_end: date | None = None
    provenance: str = Field(min_length=1, max_length=512)
    observed_at: str | None = Field(default=None, max_length=128)

    def __init__(
        self,
        given_name: str | None = None,
        family_name: str | None = None,
        use: str | None = None,
        **data,
    ):
        """Fixture convenience only; durable records contain FHIR-like fields verbatim."""
        data.setdefault("text", " ".join((given_name or "", family_name or "")).strip())
        data.setdefault("given", (given_name,) if given_name else ())
        data.setdefault("family", family_name)
        data["use"] = use if use is not None else data.get("use", "usual")
        super().__init__(**data)


class Person(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    record_id: str = Field(min_length=1, max_length=128)
    tenant: str = Field(default="experiment", min_length=1, max_length=128)
    source: str = Field(default="synthetic", min_length=1, max_length=128)
    given_name: str = ""
    family_name: str = ""
    date_of_birth: date | None = None
    scenario: str = ""
    sex: str = ""
    address: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""
    identifier_type: str | None = None
    identifier: str | None = None
    identifier_system: str | None = None
    identifier_assigner: str | None = None
    identifier_form: Literal["full", "partial_last4", "partial_other"] | None = None
    # Caller assertion only. Format checks never set this, and it does not prove ownership.
    identifier_verified: bool = False


@dataclass(frozen=True)
class IdentifierAssessment:
    """Typed identifier quality. `normalized_key` is for scoring, not for logs or APIs."""

    type_code: str
    system: str
    assigner: str | None
    value_form: str
    quality_state: str
    trust_tier: str
    block_exact: bool
    scope_label: str
    reason_codes: tuple[str, ...]
    normalized_key: str | None = None
    authenticity_claimed: bool = False

    def public_dict(self) -> dict[str, object]:
        """Quality metadata with no identifier value and no authenticity claim."""
        return {
            "type_code": self.type_code,
            "system": self.system,
            "assigner": self.assigner,
            "value_form": self.value_form,
            "quality_state": self.quality_state,
            "trust_tier": self.trust_tier,
            "block_exact": self.block_exact,
            "scope_label": self.scope_label,
            "reason_codes": list(self.reason_codes),
            "authenticity_claimed": False,
            "format_is_not_authenticity": True,
            "ownership_claimed": False,
        }


@dataclass(frozen=True)
class NameParse:
    kind: str
    given_tokens: tuple[str, ...]
    family_tokens: tuple[str, ...]
    provenance: str
    hypothesis: str


@dataclass(frozen=True)
class NormalizedPerson:
    record: Person
    given_name: str
    family_name: str
    date_of_birth: date | None
    sex: str
    street_key: str
    house_number: str
    unit: str
    city: str
    postal_code: str
    identifier: tuple[str, str, str] | None
    nysiis_name: str
    name_history: tuple[NameObservation, ...] = ()
    name_keys: tuple[NameParse, ...] = ()
    identifier_assessment: IdentifierAssessment | None = None


class Comparison(StrEnum):
    AGREEMENT = "agreement"
    PARTIAL = "partial"
    DISAGREEMENT = "disagreement"
    EXACT = "exact"
    DAY_OR_MONTH = "day_or_month"
    TRANSPOSITION = "transposition"
    NICKNAME = "nickname"
    PHONETIC = "phonetic"
    DISTANCE_1 = "distance_1"
    DISTANCE_2 = "distance_2"
    DISTANCE_3_7 = "distance_3_7"


@dataclass
class FieldContribution:
    field: str
    comparison: str
    m_probability: float | None = None
    u_probability: float | None = None
    contribution: float | None = None
    missing: bool = False
    hypothesis: str | None = None
    non_scoring: bool = False
    outcome: str | None = None
    marginal_contribution: float | None = None


@dataclass
class Candidate:
    left: str
    right: str
    labels: set[str]


@dataclass
class MatchResult:
    left: str
    right: str
    blocking_passes: list[str]
    raw_score: float
    decision: str
    contributions: list[FieldContribution]
    algorithm_version: str
    automatic_linking_enabled: bool = False
    left_source: str = "synthetic"
    right_source: str = "synthetic"
    route: str = "no_automatic_execution"
    diagnostics: dict | None = None
    score_scale: str = "uncalibrated_log_odds"
    calibrated_probability: float | None = None


@dataclass
class SyntheticDataset:
    people: list[Person]
    labels: dict[tuple[str, str], bool]
    groups: list[list[str]] = field(default_factory=list)
