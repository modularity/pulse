"""Resource discovery: scan descriptions and search GitHub for docs/migration guides."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from src.models import Category, ChangeEntry

_SCAN_LINE_LIMIT = 200

_ANY_URL_PATTERN = re.compile(r"https?://[^\s\)>]+")

_BREAKING_HEADINGS = re.compile(
    r"^#{1,3}\s+.*(?:migration|breaking|upgrade|deprecat)",
    re.IGNORECASE | re.MULTILINE,
)
_FEATURE_HEADINGS = re.compile(
    r"^#{1,3}\s+.*(?:usage|getting started|example|documentation)",
    re.IGNORECASE | re.MULTILINE,
)

_SEARCH_WORTHY = {Category.breaking_change, Category.deprecation, Category.feature}


@dataclass
class Resource:
    """A discovered resource with a human-readable label and a URL/reference."""

    label: str
    url: str


def scan_description(
    description: str | None,
    category: Category,
    repo: str,
) -> list[Resource]:
    """Scan a change description for relevant resources.

    Checks markdown headings and URL patterns relevant to the given category.
    Scanning is limited to the first 200 lines of the description.
    """
    if not description:
        return []

    lines = description.splitlines()[:_SCAN_LINE_LIMIT]
    text = "\n".join(lines)

    resources: list[Resource] = []
    seen_urls: set[str] = set()

    # Heading-based detection
    if category in (Category.breaking_change, Category.deprecation):
        if _BREAKING_HEADINGS.search(text):
            resources.append(
                Resource(
                    label="Migration section in release body",
                    url=f"https://github.com/{repo}",
                )
            )
    elif category == Category.feature:
        if _FEATURE_HEADINGS.search(text):
            resources.append(
                Resource(
                    label="Documentation section in release body",
                    url=f"https://github.com/{repo}",
                )
            )

    # URL extraction — doc patterns
    for url in _ANY_URL_PATTERN.findall(text):
        # Normalise — strip trailing punctuation that may bleed in
        url = url.rstrip(".,;:\"'")
        if url in seen_urls:
            continue
        if _is_doc_url(url):
            seen_urls.add(url)
            resources.append(Resource(label="Documentation link", url=url))

    return resources


def _is_doc_url(url: str) -> bool:
    """Return True when *url* looks like a documentation or migration resource."""
    doc_path_patterns = (
        "/docs/",
        "/wiki/",
    )
    for pat in doc_path_patterns:
        if pat in url:
            return True
    blob_patterns = (".md", "MIGRATION", "CHANGELOG", "UPGRADE")
    if "/blob/" in url:
        for pat in blob_patterns:
            if pat in url:
                return True
    doc_host_patterns = ("docs.", "readthedocs.io", "readthedocs.org")
    try:
        from urllib.parse import urlparse

        host = urlparse(url).netloc
        for pat in doc_host_patterns:
            if pat in host:
                return True
    except Exception:
        pass
    return False


def search_repo_for_resources(
    repo: str,
    category: Category,
    title: str,
) -> list[Resource]:
    """Run ``gh search code`` to find relevant docs/migration files.

    Best-effort: returns empty list on timeout or any error.
    """
    if category in (Category.breaking_change, Category.deprecation):
        keyword = "migration"
    else:
        # Feature: extract a useful keyword from the title
        keyword = _extract_keyword(title)

    try:
        result = subprocess.run(
            [
                "gh",
                "search",
                "code",
                keyword,
                "--repo",
                repo,
                "--filename",
                "*.md",
                "--limit",
                "5",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return []

    resources: list[Resource] = []
    for line in result.stdout.splitlines():
        # Format: {repo}:{path}: {matched line}
        parts = line.split(":", 2)
        if len(parts) < 2:
            continue
        # parts[0] = owner/repo (contains a '/'), parts[1] = file path
        path = parts[1].strip()
        if not path:
            continue
        url = f"https://github.com/{repo}/blob/HEAD/{path.lstrip('/')}"
        resources.append(Resource(label=f"Docs: {path}", url=url))

    return resources


_CONVENTIONAL_COMMIT_PREFIX = re.compile(
    r"^(?:feat|fix|chore|docs|refactor|style|test|perf)(?:\([^)]*\))?:\s*",
    re.IGNORECASE,
)
_COMMON_VERB_PREFIX = re.compile(
    r"^(?:add|support|implement|introduce|update|remove|improve)\s+",
    re.IGNORECASE,
)


def _extract_keyword(title: str) -> str:
    """Extract a useful search keyword from a change title.

    Strips common conventional-commit prefixes and filler words, then returns
    the first remaining capitalised or meaningful word.
    """
    # Strip conventional commit prefixes
    title = _CONVENTIONAL_COMMIT_PREFIX.sub("", title)
    # Strip common filler verbs at the start
    title = _COMMON_VERB_PREFIX.sub("", title)
    words = title.split()
    return words[0] if words else "migration"


async def discover_resources(entry: ChangeEntry) -> list[Resource]:
    """Discover resources for a change entry.

    1. Scan the description first.
    2. Fall back to ``gh search code`` only when scan is empty and the
       category warrants a search.
    """
    results = scan_description(entry.description, entry.category, entry.repo)
    if results:
        return results
    if entry.category in _SEARCH_WORTHY:
        results = search_repo_for_resources(entry.repo, entry.category, entry.title)
    return results
