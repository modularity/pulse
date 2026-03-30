from __future__ import annotations

import json
from pathlib import Path

from src.models import Category, Priority

_RULES_PATH = Path(__file__).parent.parent / "data" / "action_rules.json"

with _RULES_PATH.open() as _f:
    _RULESET: dict[str, dict[str, list[str]]] = json.load(_f)


def recommend_actions(category: Category, priority: Priority) -> list[str]:
    """Return action strings for the given category + priority.

    Returns [] when priority is Priority.ignore, or when no entry exists
    in the ruleset for the combination.
    Returns a copy of the stored list (caller mutation-safe).
    """
    if priority == Priority.ignore:
        return []
    stored = _RULESET.get(category.value, {}).get(priority.value, [])
    return list(stored)
