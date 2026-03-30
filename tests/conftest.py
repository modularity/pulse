from datetime import datetime, timedelta, timezone

import pytest

from src.models import (
    Category,
    ChangeEntry,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.store import FeedStore, FileStore

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SEEDED_REPOS = ("octocat/hello-world", "psf/requests")


def _make_seeded_changes(now: datetime) -> list[ChangeEntry]:
    return [
        ChangeEntry(
            repo="octocat/hello-world",
            source_type=SourceType.release,
            title="v2.0.0 - Major Release",
            description="Breaking changes and new features in the v2 series.",
            category=Category.breaking_change,
            author="octocat",
            timestamp=now - timedelta(days=6),
            url="https://github.com/octocat/hello-world/releases/tag/v2.0.0",
        ),
        ChangeEntry(
            repo="octocat/hello-world",
            source_type=SourceType.pull_request,
            title="Add dark mode support",
            description="Implements dark mode across all views.",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(days=4),
            url="https://github.com/octocat/hello-world/pull/42",
        ),
        ChangeEntry(
            repo="psf/requests",
            source_type=SourceType.pull_request,
            title="Fix SSL certificate verification bug",
            description="Resolves a regression introduced in v2.31.0. Closes #1234.",
            category=Category.bugfix,
            author="bob",
            timestamp=now - timedelta(days=3),
            url="https://github.com/psf/requests/pull/99",
        ),
        ChangeEntry(
            repo="psf/requests",
            source_type=SourceType.release,
            title="v2.32.0",
            description="Deprecates legacy auth helpers; see migration guide.",
            category=Category.deprecation,
            author="sigmavirus24",
            timestamp=now - timedelta(days=1),
            url="https://github.com/psf/requests/releases/tag/v2.32.0",
        ),
        ChangeEntry(
            repo="psf/requests",
            source_type=SourceType.pull_request,
            title="Switch CI to GitHub Actions",
            description="Replaces Travis CI with a GitHub Actions workflow.",
            category=Category.other,
            author="noidodoid",
            timestamp=now - timedelta(hours=6),
            url="https://github.com/psf/requests/pull/100",
        ),
    ]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def file_store(tmp_path):
    """Empty FileStore backed by a temp file — for CLI tests that patch _load_store()."""
    return FileStore(tmp_path / "store.json")


@pytest.fixture()
def store():
    """Fresh, empty FeedStore with no watchlist entries or changes."""
    return FeedStore()


@pytest.fixture()
def seeded_store():
    """FeedStore pre-populated with 5 ChangeEntry objects across 2 repos.

    Repos: octocat/hello-world, psf/requests
    Source types: mix of release and pull_request
    Categories: breaking_change, feature, bugfix, deprecation, other
    Timestamps: spread across the last 7 days relative to fixture creation time
    """
    s = FeedStore()
    for repo in _SEEDED_REPOS:
        s.add_repo(WatchlistEntry(repo=repo, source=WatchlistSource.manual))
    s.add_changes(_make_seeded_changes(datetime.now(timezone.utc)))
    return s


@pytest.fixture()
def mock_github_releases_response():
    """Two-item list matching GitHub's GET /repos/{owner}/{repo}/releases format."""
    return [
        {
            "id": 101,
            "tag_name": "v1.5.0",
            "name": "v1.5.0 - Performance improvements",
            "body": "## What's Changed\n\n- Faster startup time\n- Reduced memory footprint",
            "author": {"login": "octocat"},
            "published_at": "2026-02-18T10:00:00Z",
            "html_url": "https://github.com/octocat/hello-world/releases/tag/v1.5.0",
            "draft": False,
            "prerelease": False,
        },
        {
            "id": 102,
            "tag_name": "v1.6.0-beta",
            "name": "v1.6.0 Beta",
            "body": "## Beta Features\n\n- Experimental plugin support\n- New theming API",
            "author": {"login": "monalisa"},
            "published_at": "2026-02-19T14:30:00Z",
            "html_url": "https://github.com/octocat/hello-world/releases/tag/v1.6.0-beta",
            "draft": False,
            "prerelease": True,
        },
    ]


@pytest.fixture()
def mock_github_prs_response():
    """Three-item list matching GitHub's GET /repos/{owner}/{repo}/pulls format.

    All three PRs are merged (merged_at is set). Labels vary per PR to exercise
    multi-label and label-free paths.
    """
    return [
        {
            "id": 201,
            "number": 55,
            "title": "Add caching layer",
            "body": "Introduces an in-memory cache to reduce redundant API calls.",
            "user": {"login": "alice"},
            "labels": [
                {
                    "name": "enhancement",
                    "color": "a2eeef",
                    "description": "New feature or request",
                },
            ],
            "state": "closed",
            "merged_at": "2026-02-17T09:15:00Z",
            "html_url": "https://github.com/octocat/hello-world/pull/55",
        },
        {
            "id": 202,
            "number": 56,
            "title": "Fix race condition in worker pool",
            "body": "Resolves a race condition that caused occasional deadlocks under high load.",
            "user": {"login": "bob"},
            "labels": [
                {
                    "name": "bug",
                    "color": "d73a4a",
                    "description": "Something isn't working",
                },
            ],
            "state": "closed",
            "merged_at": "2026-02-18T16:45:00Z",
            "html_url": "https://github.com/octocat/hello-world/pull/56",
        },
        {
            "id": 203,
            "number": 57,
            "title": "Deprecate v1 auth endpoint",
            "body": "Marks the legacy `/auth/v1` endpoint as deprecated and adds runtime warnings.",
            "user": {"login": "carol"},
            "labels": [
                {
                    "name": "deprecation",
                    "color": "e4e669",
                    "description": "Marks deprecated functionality",
                },
                {
                    "name": "documentation",
                    "color": "0075ca",
                    "description": "Improvements or additions to documentation",
                },
            ],
            "state": "closed",
            "merged_at": "2026-02-19T11:00:00Z",
            "html_url": "https://github.com/octocat/hello-world/pull/57",
        },
    ]
