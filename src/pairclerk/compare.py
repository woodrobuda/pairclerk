"""Independent, interpretable comparisons and weighted Fellegi--Sunter log-odds."""

from __future__ import annotations

import math

from .config import DEFAULT_CONFIG, FIELDS, LEVELS, SCORING_PARAMETER_VERSION, MatchConfig
from .evidence_policy import decide, pair_diagnostics
from .identifier_quality import identifier_contribution
from .models import Comparison, FieldContribution, MatchResult, NormalizedPerson


def edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        nxt = [i]
        for j, cb in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (ca != cb)))
        row = nxt
    return row[-1]


def name_hypotheses(
    a: NormalizedPerson, b: NormalizedPerson, config: MatchConfig
) -> list[FieldContribution]:
    """Alternate interpretations are evidence, never destructive name equivalences."""
    a_keys, b_keys = set(a.name_keys), set(b.name_keys)
    explanations = []
    # Both observations include the same generic alternate interpretation; do not require
    # every arbitrary parse to agree, only that the reversed observed pair is possible.
    if (
        config.enable_name_order_hypothesis
        and a.given_name == b.family_name
        and a.family_name == b.given_name
    ):
        explanations.append(
            FieldContribution(
                "name_order",
                "partial",
                hypothesis="configured_order_hypothesis; weaker and never sufficient alone",
            )
        )
    for kind in ("configured_suffix_hypothesis", "configured_transliteration_hypothesis"):
        if ({p for p in a_keys if p.kind == kind} & b_keys) or (
            {p for p in b_keys if p.kind == kind} & a_keys
        ):
            explanations.append(
                FieldContribution(
                    "name_alternative",
                    "partial",
                    hypothesis=kind + "; scored separately when configured",
                )
            )
    if explanations:
        return explanations
    for left in a.name_keys:
        if left.kind not in ("declared", "token_boundary_hypothesis"):
            continue
        for right in b.name_keys:
            if right.kind not in ("declared", "token_boundary_hypothesis"):
                continue
            # An unordered partial-token overlap only; no ethnicity or household rule.
            if not set(right.family_tokens) & set(left.family_tokens):
                continue
            if right.family_tokens != left.family_tokens and (
                set(left.given_tokens) & set(right.family_tokens)
                or set(right.given_tokens) & set(left.family_tokens)
            ):
                return [
                    FieldContribution(
                        "name_order",
                        "partial",
                        hypothesis="generic family-token composition; never automatic alone",
                    )
                ]
    return [
        FieldContribution(
            "name_structure", "disagreement", hypothesis="no recorded alternate name evidence"
        )
    ]


def compare_name_hypotheses(a, b, config):
    return name_hypotheses(a, b, config)


def address_contribution(a: NormalizedPerson, b: NormalizedPerson) -> FieldContribution:
    """House, street, and unit are different evidence. Street alone is not proof."""
    if not a.street_key or not b.street_key:
        return FieldContribution("address", "missing", missing=True, outcome="missing_street")
    if a.street_key != b.street_key:
        return FieldContribution("address", "disagreement:different", outcome="street_disagreement")
    if a.house_number and b.house_number and a.house_number != b.house_number:
        return FieldContribution(
            "address",
            "disagreement:house_conflict",
            outcome="house_number_conflict",
            hypothesis="different house numbers are not full address agreement and are not a move veto",
        )
    if a.unit and b.unit and a.unit != b.unit:
        return FieldContribution(
            "address",
            "partial:unit_conflict",
            outcome="unit_conflict_not_veto",
            hypothesis="different units are not full address agreement and are not a veto",
        )
    if not a.house_number or not b.house_number:
        return FieldContribution(
            "address",
            "partial:street_only",
            outcome="street_only_not_proof",
            hypothesis="street without a house number is not independent proof",
        )
    return FieldContribution("address", "agreement:full", outcome="full_address")


def compare(a: NormalizedPerson, b: NormalizedPerson, config: MatchConfig = DEFAULT_CONFIG):
    if a.record.tenant != b.record.tenant:
        raise ValueError("Cross-tenant comparison is forbidden")
    result = [identifier_contribution(a, b)]
    if a.date_of_birth is None or b.date_of_birth is None:
        result.append(FieldContribution("birth_date", "missing", missing=True))
    else:
        x, y = a.date_of_birth, b.date_of_birth
        delta = abs((x - y).days)
        if delta == 0:
            s, why = Comparison.AGREEMENT, "exact"
        elif delta <= 2:
            s, why = Comparison.PARTIAL, Comparison.DISTANCE_1
        elif delta <= 7:
            s, why = Comparison.PARTIAL, Comparison.DISTANCE_3_7
        elif x.year == y.year and x.day == y.month and x.month == y.day:
            s, why = Comparison.PARTIAL, Comparison.TRANSPOSITION
        elif (x.year, x.month) == (y.year, y.month):
            s, why = Comparison.DISAGREEMENT, Comparison.DAY_OR_MONTH
        else:
            s, why = Comparison.DISAGREEMENT, "different"
        result.append(FieldContribution("birth_date", f"{s}:{why}"))
    for field in ("given_name", "family_name", "address", "city", "postal_code", "sex"):
        if field in ("given_name", "family_name"):
            left, right = (
                (a.given_name, b.given_name)
                if field == "given_name"
                else (a.family_name, b.family_name)
            )
        elif field == "address":
            result.append(address_contribution(a, b))
            continue
        elif field == "city":
            left, right = a.city, b.city
        elif field == "postal_code":
            left, right = a.postal_code, b.postal_code
        else:
            left, right = a.sex, b.sex
        if not left or not right:
            result.append(FieldContribution(field, "missing", missing=True))
            continue
        s = Comparison.AGREEMENT if left == right else None
        why = "exact"
        if s is None:
            d = edit_distance(left, right)
            if (
                d == 1
                and field != "sex"
                and max(len(left), len(right)) >= 4
                and field != "identifier"
            ):
                s, why = Comparison.PARTIAL, Comparison.DISTANCE_1
            elif d == 2 and min(len(left), len(right)) >= 6:
                s, why = Comparison.PARTIAL, Comparison.DISTANCE_2
            elif (
                field == "family_name"
                and config.use_nysiis
                and a.nysiis_name
                and a.nysiis_name == b.nysiis_name
                and a.given_name == b.given_name
                and a.given_name.isascii()
                and a.family_name.isascii()
            ):
                # Phonetics is only a surname agreement bonus. Opposite given/family reorderings
                # cannot rely on an inadvertent reversal-specific phonetic comparison at all.
                s, why = Comparison.PARTIAL, Comparison.PHONETIC
            else:
                s, why = Comparison.DISAGREEMENT, "different"
        extras = name_hypotheses(a, b, config) if field == "family_name" else []
        if s == Comparison.DISAGREEMENT and extras and extras[0].comparison == "partial":
            result.append(
                FieldContribution(field, Comparison.PARTIAL, hypothesis=extras[0].hypothesis)
            )
        else:
            result.append(FieldContribution(field, f"{s}:{why}"))
    return result


def scored_level(c):
    return c.comparison.split(":", 1)[0]


def prior(p, n):
    return (p + 1.0) / (p + n + 2.0)


def initialize_parameters(cfg):
    m = {f: {level: 0 for level in LEVELS} for f in FIELDS}
    u = {f: {level: 0 for level in LEVELS} for f in FIELDS}
    for f in FIELDS:
        m[f].update(agreement=0.93, partial=0.05, disagreement=0.02)
        u[f].update(
            agreement=0.005 if f == "identifier" else 0.08,
            partial=0.04,
            disagreement=0.955 if f == "identifier" else 0.88,
        )
    return MatchConfig(
        **{
            **cfg.__dict__,
            "m_probabilities": m,
            "u_probabilities": u,
            "parameter_version": SCORING_PARAMETER_VERSION,
        }
    )


_ZERO_WEIGHT_OUTCOMES = frozenset(
    {
        "mrn_difference_not_blanket_veto",
        "house_number_conflict",
        "street_only_not_proof",
        "unit_conflict_not_veto",
    }
)
_NAME_FIELDS = frozenset({"given_name", "family_name"})
_GEO_FIELDS = frozenset({"address", "city", "postal_code"})


def _collapse_dependent_group(contributions, fields: frozenset[str]) -> None:
    """Positive dependence bound: keep the strongest component, do not add the rest.

    Negative components are not stacked either, so one move is not three vetoes.
    This is an experimental bound, not a calibrated joint probability.
    """
    members = [item for item in contributions if item.field in fields and item.contribution is not None]
    for sign, choose in ((1, max), (-1, min)):
        subset = [item for item in members if item.contribution * sign > 0]
        if len(subset) < 2:
            continue
        keeper = choose(subset, key=lambda item: item.contribution)
        note = "correlated_positive_not_added" if sign > 0 else "correlated_negative_not_stacked"
        for item in subset:
            if item.marginal_contribution is None:
                item.marginal_contribution = item.contribution
            if item is not keeper:
                item.contribution = 0.0
                item.hypothesis = f"{item.hypothesis}; {note}" if item.hypothesis else note


def score(contributions, config, prior_odds):
    if not config.m_probabilities or not config.u_probabilities:
        raise ValueError("Calibrate before scoring.")
    if config.parameter_version != SCORING_PARAMETER_VERSION:
        raise ValueError(
            "Scoring parameters are from an invalidated calibration; recalibrate before scoring."
        )
    for c in contributions:
        if c.missing or c.non_scoring:
            continue
        # These outcomes stay visible and add no weight. Missing identifiers are unchanged above.
        if c.outcome in _ZERO_WEIGHT_OUTCOMES:
            c.marginal_contribution = 0.0
            c.contribution = 0.0
            continue
        m, u = (
            config.m_probabilities[c.field][scored_level(c)],
            max(config.u_probabilities[c.field][scored_level(c)], 1e-6),
        )
        # Provisional explicit safety caps: common unresolved sex cannot support strong evidence.
        # A scored short identifier cannot be equated to a population-level identifier.
        if c.field == "sex" and scored_level(c) == Comparison.AGREEMENT:
            m, u = min(m, 0.65), max(u, 0.45)
        if c.field == "identifier" and c.hypothesis and c.hypothesis.startswith("short qualified"):
            m, u = min(m, 0.2), max(u, 0.75)
        c.m_probability, c.u_probability = m, u
        c.contribution = math.log(m / u)
        c.marginal_contribution = c.contribution
    _collapse_dependent_group(contributions, _NAME_FIELDS)
    _collapse_dependent_group(contributions, _GEO_FIELDS)
    return prior_odds + sum(c.contribution for c in contributions if c.contribution)


def link_eligible(contributions) -> bool:
    """Require positive independent evidence beyond deliberately weak sex or identifiers."""
    present = {
        c.field
        for c in contributions
        if not c.missing
        and scored_level(c) in (Comparison.AGREEMENT, Comparison.PARTIAL)
        and c.contribution is not None
        and c.contribution > 0
    }
    return bool(present - {"sex", "identifier"})


def compare_pair(candidate, by_id, config, prior_odds):
    from .config import ALGORITHM_VERSION

    a, b = by_id[candidate.left], by_id[candidate.right]
    contributions = compare(a, b, config)
    raw = score(contributions, config, prior_odds)
    eligible = link_eligible(contributions)
    diagnostics = pair_diagnostics(contributions)
    decision = decide(
        raw, config.link_threshold, config.review_threshold, eligible, diagnostics
    )
    return MatchResult(
        candidate.left,
        candidate.right,
        sorted(candidate.labels),
        raw,
        decision,
        contributions,
        ALGORITHM_VERSION,
        False,
        left_source=a.record.source,
        right_source=b.record.source,
        diagnostics=diagnostics,
        score_scale="uncalibrated_log_odds",
        calibrated_probability=None,
    )
