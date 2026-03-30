"""Unit tests for src/sync.py — _parse_ts and sync_repo."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from src.models import Category, SourceType, WatchlistEntry, WatchlistSource
from src.store import FeedStore
from src.sync import _parse_ts, sync_repo

REPO = "octocat/hello-world"


def _make_store(repo: str = REPO) -> FeedStore:
    s = FeedStore()
    s.add_repo(WatchlistEntry(repo=repo, source=WatchlistSource.manual))
    return s


def _pr(
    merged_at: str | None = "2026-02-18T10:00:00Z",
    labels: list[dict] | None = None,
    number: int = 55,
    title: str = "Add caching layer",
    login: str = "alice",
) -> dict:
    return {
        "id": 201,
        "number": number,
        "title": title,
        "user": {"login": login},
        "labels": labels or [],
        "merged_at": merged_at,
        "html_url": f"https://github.com/{REPO}/pull/{number}",
    }


def _release(
    published_at: str | None = "2026-02-18T10:00:00Z",
    name: str | None = "v1.5.0",
    tag_name: str = "v1.5.0",
    author: dict | None = None,
) -> dict:
    base: dict = {
        "id": 101,
        "tag_name": tag_name,
        "name": name,
        "body": "Release body",
        "published_at": published_at,
        "html_url": f"https://github.com/{REPO}/releases/tag/{tag_name}",
    }
    if author is not None:
        base["author"] = author
    return base


# ---------------------------------------------------------------------------
# _parse_ts
# ---------------------------------------------------------------------------


class TestParseTs:
    def test_parses_z_suffix_timestamp(self):
        result = _parse_ts("2026-02-18T10:00:00Z")
        assert result == datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        assert result.tzinfo is not None

    def test_parses_plus_zero_offset_timestamp(self):
        result = _parse_ts("2026-02-18T10:00:00+00:00")
        assert result == datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        assert result.tzinfo is not None


# ---------------------------------------------------------------------------
# sync_repo — PR ingestion
# ---------------------------------------------------------------------------


class TestSyncRepoPRIngestion:
    @pytest.mark.asyncio
    async def test_builds_change_entry_from_merged_pr(self):
        store = _make_store()
        pr = _pr(
            merged_at="2026-02-18T10:00:00Z",
            labels=[{"name": "bug"}],
            number=55,
            title="Fix crash on startup",
            login="alice",
        )
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 1
        entries = store.query_changes(source_type=SourceType.pull_request)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.source_type == SourceType.pull_request
        assert entry.repo == REPO

    @pytest.mark.asyncio
    async def test_pr_entry_fields_set_correctly(self):
        store = _make_store()
        pr = _pr(
            merged_at="2026-02-18T10:00:00Z",
            labels=[{"name": "bug", "color": "d73a4a"}],
            number=55,
            title="Fix crash on startup",
            login="alice",
        )
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.pull_request)[0]
        assert entry.title == "Fix crash on startup"
        assert entry.author == "alice"
        assert entry.timestamp == datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        assert entry.url == f"https://github.com/{REPO}/pull/55"
        assert entry.metadata["pr_number"] == "55"
        assert json.loads(entry.metadata["labels"]) == ["bug"]

    @pytest.mark.asyncio
    async def test_skips_pr_with_null_merged_at(self):
        store = _make_store()
        pr = _pr(merged_at=None)
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 0
        assert store.query_changes() == []

    @pytest.mark.asyncio
    async def test_since_filter_excludes_pr_at_or_before_cutoff(self):
        store = _make_store()
        since = datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        # merged_at exactly equal to since — should be excluded
        pr = _pr(merged_at="2026-02-18T10:00:00Z")
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            count = await sync_repo(REPO, since=since, store=store)

        assert count == 0

    @pytest.mark.asyncio
    async def test_since_filter_includes_pr_after_cutoff(self):
        store = _make_store()
        since = datetime(2026, 2, 17, 0, 0, 0, tzinfo=timezone.utc)
        pr = _pr(merged_at="2026-02-18T10:00:00Z")
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            count = await sync_repo(REPO, since=since, store=store)

        assert count == 1

    @pytest.mark.asyncio
    async def test_categorize_called_with_label_names_and_title(self):
        store = _make_store()
        pr = _pr(
            labels=[{"name": "bug", "color": "d73a4a"}],
            title="Fix crash on startup",
        )
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.pull_request)[0]
        assert entry.category == Category.bugfix

    @pytest.mark.asyncio
    async def test_pr_entry_has_deterministic_id(self):
        store = _make_store()
        pr = _pr(number=55)
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.pull_request)[0]
        assert entry.id == f"{REPO}:pr:55"

    @pytest.mark.asyncio
    async def test_resync_same_pr_produces_same_id(self):
        pr = _pr(number=55)
        no_releases = AsyncMock(return_value=[])
        same_pr = AsyncMock(return_value=[pr])

        store1 = _make_store()
        with (
            patch("src.sync.fetch_releases", new=no_releases),
            patch("src.sync.fetch_merged_prs", new=same_pr),
        ):
            await sync_repo(REPO, since=None, store=store1)
        first_id = store1.query_changes(source_type=SourceType.pull_request)[0].id

        store2 = _make_store()
        with (
            patch("src.sync.fetch_releases", new=no_releases),
            patch("src.sync.fetch_merged_prs", new=same_pr),
        ):
            await sync_repo(REPO, since=None, store=store2)
        second_id = store2.query_changes(source_type=SourceType.pull_request)[0].id

        assert first_id == second_id


# ---------------------------------------------------------------------------
# sync_repo — release ingestion
# ---------------------------------------------------------------------------


class TestSyncRepoReleaseIngestion:
    @pytest.mark.asyncio
    async def test_builds_change_entry_from_release(self):
        store = _make_store()
        rel = _release(author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 1
        entries = store.query_changes(source_type=SourceType.release)
        assert len(entries) == 1
        assert entries[0].source_type == SourceType.release

    @pytest.mark.asyncio
    async def test_release_entry_fields_set_correctly(self):
        store = _make_store()
        rel = _release(
            published_at="2026-02-18T10:00:00Z",
            name="v1.5.0 - Perf improvements",
            tag_name="v1.5.0",
            author={"login": "octocat"},
        )
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.release)[0]
        assert entry.title == "v1.5.0 - Perf improvements"
        assert entry.author == "octocat"
        assert entry.timestamp == datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        assert entry.url == f"https://github.com/{REPO}/releases/tag/v1.5.0"
        assert entry.metadata["tag_name"] == "v1.5.0"

    @pytest.mark.asyncio
    async def test_release_falls_back_to_tag_name_when_name_is_none(self):
        store = _make_store()
        rel = _release(name=None, tag_name="v2.0.0", author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.release)[0]
        assert entry.title == "v2.0.0"

    @pytest.mark.asyncio
    async def test_release_missing_author_defaults_to_empty_string(self):
        store = _make_store()
        # No "author" key in release dict at all
        rel = _release(author=None)
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.release)[0]
        assert entry.author == ""

    @pytest.mark.asyncio
    async def test_skips_release_with_null_published_at(self):
        store = _make_store()
        rel = _release(published_at=None, author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 0

    @pytest.mark.asyncio
    async def test_since_filter_excludes_release_at_or_before_cutoff(self):
        store = _make_store()
        since = datetime(2026, 2, 18, 10, 0, 0, tzinfo=timezone.utc)
        rel = _release(published_at="2026-02-18T10:00:00Z", author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            count = await sync_repo(REPO, since=since, store=store)

        assert count == 0

    @pytest.mark.asyncio
    async def test_since_filter_includes_release_after_cutoff(self):
        store = _make_store()
        since = datetime(2026, 2, 17, 0, 0, 0, tzinfo=timezone.utc)
        rel = _release(published_at="2026-02-18T10:00:00Z", author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            count = await sync_repo(REPO, since=since, store=store)

        assert count == 1

    @pytest.mark.asyncio
    async def test_categorize_called_with_empty_labels_for_releases(self):
        store = _make_store()
        rel = _release(
            name="v1.0.0 - breaking change",
            tag_name="v1.0.0",
            author={"login": "octocat"},
        )
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.release)[0]
        assert entry.category == Category.breaking_change

    @pytest.mark.asyncio
    async def test_release_entry_has_deterministic_id(self):
        store = _make_store()
        rel = _release(tag_name="v1.5.0", author={"login": "octocat"})
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[rel])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.query_changes(source_type=SourceType.release)[0]
        assert entry.id == f"{REPO}:release:v1.5.0"

    @pytest.mark.asyncio
    async def test_resync_same_release_produces_same_id(self):
        rel = _release(tag_name="v1.5.0", author={"login": "octocat"})
        no_prs = AsyncMock(return_value=[])
        same_release = AsyncMock(return_value=[rel])

        store1 = _make_store()
        with (
            patch("src.sync.fetch_releases", new=same_release),
            patch("src.sync.fetch_merged_prs", new=no_prs),
        ):
            await sync_repo(REPO, since=None, store=store1)
        first_id = store1.query_changes(source_type=SourceType.release)[0].id

        store2 = _make_store()
        with (
            patch("src.sync.fetch_releases", new=same_release),
            patch("src.sync.fetch_merged_prs", new=no_prs),
        ):
            await sync_repo(REPO, since=None, store=store2)
        second_id = store2.query_changes(source_type=SourceType.release)[0].id

        assert first_id == second_id


# ---------------------------------------------------------------------------
# sync_repo — orchestration
# ---------------------------------------------------------------------------


class TestSyncRepoOrchestration:
    @pytest.mark.asyncio
    async def test_returns_count_of_newly_added_entries(self):
        store = _make_store()
        prs = [_pr(number=i, merged_at="2026-02-18T10:00:00Z") for i in range(1, 4)]
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=prs)),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 3

    @pytest.mark.asyncio
    async def test_deduplication_on_resync(self):
        store = _make_store()
        pr = _pr()
        mock_releases = AsyncMock(return_value=[])
        mock_prs = AsyncMock(return_value=[pr])
        with (
            patch("src.sync.fetch_releases", new=mock_releases),
            patch("src.sync.fetch_merged_prs", new=mock_prs),
        ):
            first = await sync_repo(REPO, since=None, store=store)

        # Second sync returns the same entry — deterministic IDs ensure dedup
        assert first == 1
        total_after_first = len(store.query_changes())

        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[pr])),
        ):
            second = await sync_repo(REPO, since=None, store=store)

        assert second == 0
        assert len(store.query_changes()) == total_after_first

    @pytest.mark.asyncio
    async def test_fetches_releases_and_prs_concurrently(self):
        store = _make_store()
        mock_releases = AsyncMock(return_value=[])
        mock_prs = AsyncMock(return_value=[])
        with (
            patch("src.sync.fetch_releases", new=mock_releases),
            patch("src.sync.fetch_merged_prs", new=mock_prs),
        ):
            await sync_repo(REPO, since=None, store=store)

        mock_releases.assert_called_once_with(REPO, None)
        mock_prs.assert_called_once_with(REPO, None)


# ---------------------------------------------------------------------------
# sync_repo — last_synced_at update
# ---------------------------------------------------------------------------


class TestSyncRepoLastSyncedAt:
    @pytest.mark.asyncio
    async def test_sync_repo_updates_last_synced_at(self):
        store = _make_store()
        assert store.get_repo(REPO).last_synced_at is None

        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.get_repo(REPO)
        assert entry.last_synced_at is not None
        assert entry.last_synced_at.tzinfo is not None

    @pytest.mark.asyncio
    async def test_sync_repo_last_synced_at_is_utc(self):
        store = _make_store()
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            await sync_repo(REPO, since=None, store=store)

        entry = store.get_repo(REPO)
        assert entry.last_synced_at.tzinfo == timezone.utc

    @pytest.mark.asyncio
    async def test_sync_repo_updates_last_synced_at_even_when_no_new_entries(self):
        store = _make_store()
        with (
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
        ):
            count = await sync_repo(REPO, since=None, store=store)

        assert count == 0
        assert store.get_repo(REPO).last_synced_at is not None
