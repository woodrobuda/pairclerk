from dataclasses import dataclass, field

ALGORITHM_VERSION = "pairclerk-fellegi-sunter-0.2"
NORMALIZATION_VERSION = "pairclerk-normalization-0.3"
# Marginal m/u values are not an independent-field decision score.
SCORING_PARAMETER_VERSION = "pairclerk-parameters-0.2-dependence-bound"
FIELDS = (
    "identifier",
    "birth_date",
    "given_name",
    "family_name",
    "address",
    "city",
    "postal_code",
    "sex",
)
LEVELS = ("agreement", "partial", "disagreement")


@dataclass(frozen=True)
class MatchConfig:
    # Raw thresholds are log-odds, not a clinical or demographic-match probability.
    link_threshold: float = 9.0
    review_threshold: float = 0.0
    automatic_linking: bool = False
    use_nysiis: bool = True
    candidate_cap_per_record: int = 25
    calibration_iterations: int = 150
    m_probabilities: dict[str, dict[str, float]] = field(default_factory=dict)
    u_probabilities: dict[str, dict[str, float]] = field(default_factory=dict)
    source_id: str = "seeded-synthetic-calibration-v1"
    parameter_version: str = ""
    enable_name_order_hypothesis: bool = True
    name_suffixes: tuple[tuple[str, str, str], ...] = ()
    transliteration_mappings: tuple[tuple[tuple[str, str], str], ...] = ()
    name_frequency_estimates: dict[str, int] = field(default_factory=dict)

    def missing_data_penalty(self) -> float:
        return 0.0


DEFAULT_CONFIG = MatchConfig()
