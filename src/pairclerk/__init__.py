"""Independent record linkage experiments. Not a Matchware implementation."""

from .config import ALGORITHM_VERSION, DEFAULT_CONFIG, MatchConfig
from .models import Person

__all__ = ["ALGORITHM_VERSION", "DEFAULT_CONFIG", "MatchConfig", "Person"]
