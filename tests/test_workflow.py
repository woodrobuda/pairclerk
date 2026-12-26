from dataclasses import replace

import pytest

from pairclerk.compare import initialize_parameters
from pairclerk.config import DEFAULT_CONFIG
from pairclerk.normalize import normalize
from pairclerk.synthetic import generate
from pairclerk.workflow import _automatic, evaluate_candidates


def test_default_returns_no_executed_merges():
    d = generate(1, 4)
    results, _, merged = evaluate_candidates(
        [normalize(p) for p in d.people], initialize_parameters(DEFAULT_CONFIG), 4, 4
    )
    assert merged == []
    assert results


def test_optin_requires_second_synthetic_only_acknowledgement(monkeypatch):
    config = replace(DEFAULT_CONFIG, automatic_linking=True)
    monkeypatch.delenv("PAIRCLERK_SYNTHETIC_AUTO_LINK", raising=False)
    with pytest.raises(RuntimeError, match="acknowledgement"):
        _automatic([], config, [])


def test_optin_never_auto_links_when_blocking_has_failure(monkeypatch):
    config = replace(DEFAULT_CONFIG, automatic_linking=True)
    monkeypatch.setenv("PAIRCLERK_SYNTHETIC_AUTO_LINK", "I_UNDERSTAND_SYNTHETIC_ONLY")
    with pytest.raises(RuntimeError, match="capped or failed"):
        _automatic([], config, [{"reason": "capped"}])


def test_optin_acknowledgement_still_executes_nothing(monkeypatch):
    config = replace(DEFAULT_CONFIG, automatic_linking=True)
    monkeypatch.setenv("PAIRCLERK_SYNTHETIC_AUTO_LINK", "I_UNDERSTAND_SYNTHETIC_ONLY")
    assert _automatic([], config, []) == []
