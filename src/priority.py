import re

from src.models import Category, ChangeEntry, Priority

# Closed list — extend only with a new test proving no regression on existing fixtures
_URGENT_CATEGORIES: frozenset[Category] = frozenset({Category.breaking_change})

_URGENT_TITLE_KEYWORDS: tuple[str, ...] = (
    "security",
    "vulnerability",
    "cve",
    "rce",
    "injection",
    "auth bypass",
)

_ACT_CATEGORIES: frozenset[Category] = frozenset(
    {
        Category.breaking_change,
        Category.deprecation,
    }
)


def _matches_urgent_keyword(title_lower: str, desc_lower: str) -> bool:
    text = title_lower + " " + desc_lower[:200]
    return any(
        re.search(r"\b" + re.escape(kw) + r"\b", text) for kw in _URGENT_TITLE_KEYWORDS
    )


def assign_priority(entry: ChangeEntry) -> Priority:
    """Assign a priority bucket to a ChangeEntry using a static rule table."""
    title_lower = entry.title.lower()
    desc_lower = (entry.description or "").lower()

    if entry.category in _URGENT_CATEGORIES:
        return Priority.urgent

    if entry.category is not Category.other and _matches_urgent_keyword(
        title_lower, desc_lower
    ):
        return Priority.urgent

    if entry.category in _ACT_CATEGORIES:
        return Priority.act

    if entry.category in (Category.feature, Category.bugfix):
        return Priority.review

    return Priority.ignore
