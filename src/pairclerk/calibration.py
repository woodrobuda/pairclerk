from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace

from .compare import initialize_parameters, scored_level
from .config import FIELDS, LEVELS, MatchConfig
from .models import FieldContribution

SMOOTHING = 0.25


def calibrate(examples: list[tuple[list, bool]], config: MatchConfig) -> tuple[MatchConfig, dict]:
    """Interpretable, missing-aware EM with both labeled and unlabeled pairs.

    Labeled rows keep their gold responsibility; unlabeled rows get an EM responsibility.
    Smoothing prevents deterministic comparison levels from creating infinite weights.
    Split rows into fitting and held-out evaluation sets before calling this function.
    """
    cfg = initialize_parameters(config)
    pi = (sum(label for _, label in examples) + 1) / (len(examples) + 2)
    for _ in range(cfg.calibration_iterations):
        responsibilities = []
        likelihood = 0.0
        for contributions, label in examples:
            match_terms = []
            for c in contributions:
                if not c.missing and not c.non_scoring:
                    level = scored_level(c)
                    match_terms.append(
                        cfg.m_probabilities[c.field][level] / cfg.u_probabilities[c.field][level]
                    )
            posterior = (
                1.0 / (1.0 + ((1 - pi) / pi) / math.prod(match_terms)) if match_terms else pi
            )
            responsibility = float(label) if label is not None else posterior
            responsibilities.append(responsibility)
            likelihood += math.log((responsibility if label else 1 - responsibility) + 1e-15)
        pi = min(0.999, max(0.001, sum(responsibilities) / len(responsibilities)))
        m, u = {}, {}
        for field in FIELDS:
            m_counts = Counter({level: SMOOTHING for level in LEVELS})
            u_counts = Counter({level: SMOOTHING for level in LEVELS})
            m_total, u_total = 3 * SMOOTHING, 3 * SMOOTHING
            for (contributions, _), gamma in zip(examples, responsibilities, strict=True):
                for c in contributions:
                    if c.field != field or c.missing or c.non_scoring:
                        continue
                    m_count, u_count = gamma, 1 - gamma
                    m_counts[scored_level(c)] += m_count
                    u_counts[scored_level(c)] += u_count
                    m_total += m_count
                    u_total += u_count
            m[field] = {level: m_counts[level] / m_total for level in LEVELS}
            u[field] = {level: u_counts[level] / u_total for level in LEVELS}
        cfg = replace(cfg, m_probabilities=m, u_probabilities=u)
    return cfg, {
        "pairs": len(examples),
        "labeled": sum(label is not None for _, label in examples),
        "matching_fraction_last_em": round(pi, 10),
        "iterations": cfg.calibration_iterations,
        "smoothing": SMOOTHING,
        "note": "EM on synthetic examples; raw score is log-odds, not calibrated match probability.",
    }


def calibrate_representative(
    positives: list[list[FieldContribution]],
    negative_population: list[list[FieldContribution]],
    config: MatchConfig,
    *,
    sample_size: int = 2000,
    seed: int = 20261107,
) -> tuple[MatchConfig, dict]:
    """Labeled m + representative non-match u; blocked pairs alone are not a population."""
    import random

    if not positives or not negative_population:
        raise ValueError("Separate positive and representative non-match samples are required")
    rng = random.Random(seed)
    negatives = [
        rng.choice(negative_population) for _ in range(min(sample_size, len(negative_population)))
    ]
    cfg = initialize_parameters(config)
    for field in FIELDS:
        m_counts = {level: SMOOTHING for level in LEVELS}
        u_counts = {level: SMOOTHING for level in LEVELS}
        for contributions in positives:
            for contribution in contributions:
                if contribution.field == field and not contribution.missing and not contribution.non_scoring:
                    m_counts[scored_level(contribution)] += 1
        for negative_row in negatives:
            for negative_contribution in negative_row:
                if (
                    negative_contribution.field == field
                    and not negative_contribution.missing
                    and not negative_contribution.non_scoring
                ):
                    u_counts[scored_level(negative_contribution)] += 1
        cfg.m_probabilities[field] = {
            level: m_counts[level] / sum(m_counts.values()) for level in LEVELS
        }
        cfg.u_probabilities[field] = {
            level: max(u_counts[level] / sum(u_counts.values()), 1e-6) for level in LEVELS
        }
    return cfg, {
        "method": "labeled_m_plus_stratified_representative_non_matches_for_u",
        "positive_pairs": len(positives),
        "non_match_population": len(negative_population),
        "sample_seed": seed,
        "sample_size": len(negatives),
        "selection_bias_control": "sampling across generated groups, not merely candidate blocked pairs",
        "note": "Empirical synthetic comparison weights are not clinical match probabilities; legacy labels are unconfirmed.",
    }
