from src.models import Category

_LABEL_MAP: dict[str, Category] = {
    "bug": Category.bugfix,
    "fix": Category.bugfix,
    "enhancement": Category.feature,
    "feature": Category.feature,
    "breaking": Category.breaking_change,
    "breaking-change": Category.breaking_change,
    "deprecation": Category.deprecation,
    "deprecated": Category.deprecation,
}

_PREFIX_MAP: dict[str, Category] = {
    "feat": Category.feature,
    "feature": Category.feature,
    "fix": Category.bugfix,
    "bug": Category.bugfix,
    "breaking": Category.breaking_change,
    "deprecate": Category.deprecation,
    "deprecated": Category.deprecation,
}

_DESCRIPTION_SCAN_LINES = 30


def categorize(
    labels: list[str], title: str, description: str | None = None
) -> Category:
    """Categorize a GitHub PR or release based on labels, title, and description.

    Labels are checked first; if no label matches, the title is searched for
    known keywords. If neither matches, the first 30 lines of the description
    are scanned for conventional commit prefixes and the most-frequent prefix
    wins (ties go to the first match). Falls back to ``Category.other`` when
    nothing matches.

    Args:
        labels: List of label names attached to the PR or release.
        title: Title of the PR or release.
        description: Optional release or PR body text.

    Returns:
        The best-matching ``Category`` for the given labels, title, and description.
    """
    # Check labels first
    for label in labels:
        key = label.lower()
        if key in _LABEL_MAP:
            return _LABEL_MAP[key]
    # Fallback: check title keywords
    title_lower = title.lower()
    for keyword, cat in _LABEL_MAP.items():
        if keyword in title_lower:
            return cat
    # Fallback: scan description for conventional commit prefixes
    if description:
        lines = description.splitlines()[:_DESCRIPTION_SCAN_LINES]
        votes: dict[Category, int] = {}
        first_seen: dict[Category, int] = {}
        order = 0
        for line in lines:
            stripped = line.strip().lstrip("*-# ")
            for prefix, cat in _PREFIX_MAP.items():
                if stripped.lower().startswith(prefix + ":"):
                    votes[cat] = votes.get(cat, 0) + 1
                    if cat not in first_seen:
                        first_seen[cat] = order
                        order += 1
                    break
        if votes:
            return max(votes, key=lambda c: (votes[c], -first_seen[c]))
    return Category.other
