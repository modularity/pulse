import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.models import (
    Category,
    ChangeEntry,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.store import FeedStore, FileStore


def _watched_store(*repos: str) -> FeedStore:
    s = FeedStore()
    for repo in repos:
        s.add_repo(WatchlistEntry(repo=repo, source=WatchlistSource.curated))
    return s


def _change(
    repo: str,
    category: Category = Category.feature,
    source_type: SourceType = SourceType.release,
    ts: datetime | None = None,
) -> ChangeEntry:
    return ChangeEntry(
        repo=repo,
        source_type=source_type,
        title="Test change",
        category=category,
        author="author",
        timestamp=ts or datetime(2025, 1, 1, tzinfo=timezone.utc),
        url="https://github.com/test/test/releases/tag/v1.0",
    )


# --- Watchlist CRUD ---


def test_add_and_list_repos():
    s = FeedStore()
    entry = WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.manual)
    s.add_repo(entry)
    assert len(s.list_repos()) == 1
    assert s.list_repos()[0].repo == "openai/openai-python"


def test_add_repo_upserts():
    s = FeedStore()
    s.add_repo(
        WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.manual)
    )
    s.add_repo(
        WatchlistEntry(
            repo="openai/openai-python",
            alias="New Alias",
            source=WatchlistSource.curated,
        )
    )
    repos = s.list_repos()
    assert len(repos) == 1
    assert repos[0].alias == "New Alias"


def test_remove_repo_returns_true_when_found():
    s = _watched_store("openai/openai-python")
    assert s.remove_repo("openai/openai-python") is True


def test_remove_repo_returns_false_when_not_found():
    s = FeedStore()
    assert s.remove_repo("does/notexist") is False


def test_get_repo_returns_none_for_unknown():
    s = FeedStore()
    assert s.get_repo("unknown/repo") is None


# --- add_changes validation ---


def test_add_changes_rejects_unwatched_repo():
    s = _watched_store("openai/openai-python")
    with pytest.raises(ValueError, match="not in the watchlist"):
        s.add_changes([_change("unknown/repo")])


def test_add_changes_rejects_naive_timestamp():
    s = _watched_store("openai/openai-python")
    entry = _change("openai/openai-python", ts=datetime(2025, 1, 1))  # naive
    with pytest.raises(ValueError, match="naive timestamp"):
        s.add_changes([entry])


def test_add_changes_deduplicates_by_id():
    s = _watched_store("openai/openai-python")
    entry = _change("openai/openai-python")
    s.add_changes([entry])
    added = s.add_changes([entry])  # same id
    assert added == []
    assert len(s.query_changes()) == 1


def test_add_changes_returns_only_new_entries():
    s = _watched_store("openai/openai-python")
    e1 = _change("openai/openai-python")
    e2 = _change("openai/openai-python")
    s.add_changes([e1])
    result = s.add_changes([e1, e2])
    assert len(result) == 1
    assert result[0].id == e2.id


# --- query_changes filters ---


def test_query_returns_all_without_filters():
    s = _watched_store("openai/openai-python")
    s.add_changes([_change("openai/openai-python"), _change("openai/openai-python")])
    assert len(s.query_changes()) == 2


def test_query_filters_by_repo():
    s = _watched_store("openai/openai-python", "fastapi/fastapi")
    s.add_changes([_change("openai/openai-python"), _change("fastapi/fastapi")])
    results = s.query_changes(repo="openai/openai-python")
    assert all(c.repo == "openai/openai-python" for c in results)
    assert len(results) == 1


def test_query_filters_by_category():
    s = _watched_store("openai/openai-python")
    s.add_changes(
        [
            _change("openai/openai-python", category=Category.bugfix),
            _change("openai/openai-python", category=Category.feature),
        ]
    )
    results = s.query_changes(category=Category.bugfix)
    assert len(results) == 1
    assert results[0].category == Category.bugfix


def test_query_filters_by_source_type():
    s = _watched_store("openai/openai-python")
    s.add_changes(
        [
            _change("openai/openai-python", source_type=SourceType.release),
            _change("openai/openai-python", source_type=SourceType.pull_request),
        ]
    )
    results = s.query_changes(source_type=SourceType.pull_request)
    assert len(results) == 1
    assert results[0].source_type == SourceType.pull_request


def test_query_filters_by_from_date():
    s = _watched_store("openai/openai-python")
    s.add_changes(
        [
            _change(
                "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
            ),
            _change(
                "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
            ),
        ]
    )
    results = s.query_changes(from_date=datetime(2025, 3, 1, tzinfo=timezone.utc))
    assert len(results) == 1
    assert results[0].timestamp.month == 6


def test_query_filters_by_to_date():
    s = _watched_store("openai/openai-python")
    s.add_changes(
        [
            _change(
                "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
            ),
            _change(
                "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
            ),
        ]
    )
    results = s.query_changes(to_date=datetime(2025, 3, 1, tzinfo=timezone.utc))
    assert len(results) == 1
    assert results[0].timestamp.month == 1


def test_query_results_sorted_descending():
    s = _watched_store("openai/openai-python")
    s.add_changes(
        [
            _change(
                "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
            ),
            _change(
                "openai/openai-python", ts=datetime(2025, 12, 1, tzinfo=timezone.utc)
            ),
            _change(
                "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
            ),
        ]
    )
    results = s.query_changes()
    timestamps = [c.timestamp for c in results]
    assert timestamps == sorted(timestamps, reverse=True)


# --- update_last_synced_at ---


class TestUpdateLastSyncedAt:
    def test_update_last_synced_at_sets_timestamp(self):
        s = _watched_store("owner/repo")
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        s.update_last_synced_at("owner/repo", dt)
        assert s.get_repo("owner/repo").last_synced_at == dt

    def test_update_last_synced_at_unknown_repo_is_noop(self):
        s = FeedStore()
        # Should not raise
        s.update_last_synced_at(
            "nonexistent/repo", datetime(2026, 1, 1, tzinfo=timezone.utc)
        )

    def test_add_repo_resets_last_synced_at_to_none(self):
        s = _watched_store("owner/repo")
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        s.update_last_synced_at("owner/repo", dt)
        assert s.get_repo("owner/repo").last_synced_at == dt
        # Re-adding (upsert) should reset last_synced_at
        s.add_repo(WatchlistEntry(repo="owner/repo", source=WatchlistSource.manual))
        assert s.get_repo("owner/repo").last_synced_at is None

    def test_update_last_synced_at_clears_sync_error(self):
        s = _watched_store("owner/repo")
        err_dt = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
        s.update_sync_error("owner/repo", "some error", err_dt)
        assert s.get_repo("owner/repo").last_sync_error == "some error"
        # Successful sync should clear the error
        ok_dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        s.update_last_synced_at("owner/repo", ok_dt)
        assert s.get_repo("owner/repo").last_sync_error is None
        assert s.get_repo("owner/repo").last_sync_error_at is None


# --- update_sync_error ---


class TestUpdateSyncError:
    def test_update_sync_error_sets_fields(self):
        s = _watched_store("owner/repo")
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        s.update_sync_error("owner/repo", "some error", dt)
        assert s.get_repo("owner/repo").last_sync_error == "some error"
        assert s.get_repo("owner/repo").last_sync_error_at == dt

    def test_update_sync_error_truncates_to_200_chars(self):
        s = _watched_store("owner/repo")
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        long_error = "x" * 300
        s.update_sync_error("owner/repo", long_error, dt)
        assert len(s.get_repo("owner/repo").last_sync_error) == 200

    def test_update_sync_error_unknown_repo_is_noop(self):
        s = FeedStore()
        # Should not raise
        s.update_sync_error(
            "nonexistent/repo", "error", datetime(2026, 1, 1, tzinfo=timezone.utc)
        )


# ---------------------------------------------------------------------------
# FileStore — fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def file_store(tmp_path):
    """Fresh FileStore backed by a temporary file."""
    return FileStore(tmp_path / "store.json")


# ---------------------------------------------------------------------------
# FileStore — Initialisation
# ---------------------------------------------------------------------------


class TestFileStoreInit:
    def test_load_recovers_from_malformed_json(self, tmp_path):
        path = tmp_path / "store.json"
        path.write_text("{not valid json", encoding="utf-8")
        with pytest.warns(UserWarning, match="malformed"):
            store = FileStore(path)
        assert store.list_repos() == []
        assert store.query_changes() == []
        bak_files = list(tmp_path.glob("store.json.bak-*"))
        assert len(bak_files) == 1


# ---------------------------------------------------------------------------
# FileStore — Watchlist CRUD (mirrors MemoryStore tests)
# ---------------------------------------------------------------------------


class TestFileStoreWatchlist:
    def test_add_and_list_repos(self, file_store):
        entry = WatchlistEntry(
            repo="openai/openai-python", source=WatchlistSource.manual
        )
        file_store.add_repo(entry)
        assert len(file_store.list_repos()) == 1
        assert file_store.list_repos()[0].repo == "openai/openai-python"

    def test_add_repo_upserts(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.manual)
        )
        file_store.add_repo(
            WatchlistEntry(
                repo="openai/openai-python",
                alias="New Alias",
                source=WatchlistSource.curated,
            )
        )
        repos = file_store.list_repos()
        assert len(repos) == 1
        assert repos[0].alias == "New Alias"

    def test_remove_repo_returns_true_when_found(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        assert file_store.remove_repo("openai/openai-python") is True

    def test_remove_repo_returns_false_when_not_found(self, file_store):
        assert file_store.remove_repo("does/notexist") is False

    def test_get_repo_returns_none_for_unknown(self, file_store):
        assert file_store.get_repo("unknown/repo") is None


# ---------------------------------------------------------------------------
# FileStore — add_changes validation (mirrors MemoryStore tests)
# ---------------------------------------------------------------------------


class TestFileStoreChanges:
    def test_add_changes_rejects_unwatched_repo(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        with pytest.raises(ValueError, match="not in the watchlist"):
            file_store.add_changes([_change("unknown/repo")])

    def test_add_changes_rejects_naive_timestamp(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        entry = _change("openai/openai-python", ts=datetime(2025, 1, 1))  # naive
        with pytest.raises(ValueError, match="naive timestamp"):
            file_store.add_changes([entry])

    def test_add_changes_deduplicates_by_id(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        entry = _change("openai/openai-python")
        file_store.add_changes([entry])
        added = file_store.add_changes([entry])  # same id
        assert added == []
        assert len(file_store.query_changes()) == 1

    def test_add_changes_returns_only_new_entries(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        e1 = _change("openai/openai-python")
        e2 = _change("openai/openai-python")
        file_store.add_changes([e1])
        result = file_store.add_changes([e1, e2])
        assert len(result) == 1
        assert result[0].id == e2.id

    def test_query_returns_all_without_filters(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [_change("openai/openai-python"), _change("openai/openai-python")]
        )
        assert len(file_store.query_changes()) == 2

    def test_query_filters_by_repo(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_repo(
            WatchlistEntry(repo="fastapi/fastapi", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [_change("openai/openai-python"), _change("fastapi/fastapi")]
        )
        results = file_store.query_changes(repo="openai/openai-python")
        assert all(c.repo == "openai/openai-python" for c in results)
        assert len(results) == 1

    def test_query_filters_by_category(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [
                _change("openai/openai-python", category=Category.bugfix),
                _change("openai/openai-python", category=Category.feature),
            ]
        )
        results = file_store.query_changes(category=Category.bugfix)
        assert len(results) == 1
        assert results[0].category == Category.bugfix

    def test_query_filters_by_source_type(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [
                _change("openai/openai-python", source_type=SourceType.release),
                _change("openai/openai-python", source_type=SourceType.pull_request),
            ]
        )
        results = file_store.query_changes(source_type=SourceType.pull_request)
        assert len(results) == 1
        assert results[0].source_type == SourceType.pull_request

    def test_query_filters_by_from_date(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [
                _change(
                    "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
                ),
                _change(
                    "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
                ),
            ]
        )
        results = file_store.query_changes(
            from_date=datetime(2025, 3, 1, tzinfo=timezone.utc)
        )
        assert len(results) == 1
        assert results[0].timestamp.month == 6

    def test_query_filters_by_to_date(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [
                _change(
                    "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
                ),
                _change(
                    "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
                ),
            ]
        )
        results = file_store.query_changes(
            to_date=datetime(2025, 3, 1, tzinfo=timezone.utc)
        )
        assert len(results) == 1
        assert results[0].timestamp.month == 1

    def test_query_results_sorted_descending(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [
                _change(
                    "openai/openai-python", ts=datetime(2025, 1, 1, tzinfo=timezone.utc)
                ),
                _change(
                    "openai/openai-python",
                    ts=datetime(2025, 12, 1, tzinfo=timezone.utc),
                ),
                _change(
                    "openai/openai-python", ts=datetime(2025, 6, 1, tzinfo=timezone.utc)
                ),
            ]
        )
        results = file_store.query_changes()
        timestamps = [c.timestamp for c in results]
        assert timestamps == sorted(timestamps, reverse=True)


# ---------------------------------------------------------------------------
# FileStore — update_last_synced_at (mirrors MemoryStore tests)
# ---------------------------------------------------------------------------


class TestFileStoreUpdateLastSyncedAt:
    def test_update_last_synced_at_sets_timestamp(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="owner/repo", source=WatchlistSource.curated)
        )
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        file_store.update_last_synced_at("owner/repo", dt)
        assert file_store.get_repo("owner/repo").last_synced_at == dt

    def test_update_last_synced_at_unknown_repo_is_noop(self, file_store):
        # Should not raise
        file_store.update_last_synced_at(
            "nonexistent/repo", datetime(2026, 1, 1, tzinfo=timezone.utc)
        )

    def test_add_repo_resets_last_synced_at_to_none(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="owner/repo", source=WatchlistSource.curated)
        )
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        file_store.update_last_synced_at("owner/repo", dt)
        assert file_store.get_repo("owner/repo").last_synced_at == dt
        # Re-adding (upsert) should reset last_synced_at
        file_store.add_repo(
            WatchlistEntry(repo="owner/repo", source=WatchlistSource.manual)
        )
        assert file_store.get_repo("owner/repo").last_synced_at is None

    def test_update_last_synced_at_clears_sync_error(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="owner/repo", source=WatchlistSource.curated)
        )
        err_dt = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
        file_store.update_sync_error("owner/repo", "some error", err_dt)
        assert file_store.get_repo("owner/repo").last_sync_error == "some error"
        ok_dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        file_store.update_last_synced_at("owner/repo", ok_dt)
        assert file_store.get_repo("owner/repo").last_sync_error is None
        assert file_store.get_repo("owner/repo").last_sync_error_at is None


# ---------------------------------------------------------------------------
# FileStore — update_sync_error (mirrors MemoryStore tests)
# ---------------------------------------------------------------------------


class TestFileStoreUpdateSyncError:
    def test_update_sync_error_sets_fields(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="owner/repo", source=WatchlistSource.curated)
        )
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        file_store.update_sync_error("owner/repo", "some error", dt)
        assert file_store.get_repo("owner/repo").last_sync_error == "some error"
        assert file_store.get_repo("owner/repo").last_sync_error_at == dt

    def test_update_sync_error_persists_across_instances(self, tmp_path):
        path = tmp_path / "store.json"
        s1 = FileStore(path)
        s1.add_repo(WatchlistEntry(repo="owner/repo", source=WatchlistSource.curated))
        dt = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
        s1.update_sync_error("owner/repo", "some error", dt)

        s2 = FileStore(path)
        assert s2.get_repo("owner/repo").last_sync_error == "some error"
        assert s2.get_repo("owner/repo").last_sync_error_at == dt

    def test_update_sync_error_unknown_repo_is_noop(self, file_store):
        # Should not raise
        file_store.update_sync_error(
            "nonexistent/repo", "error", datetime(2026, 1, 1, tzinfo=timezone.utc)
        )


# ---------------------------------------------------------------------------
# FileStore — count_for_repo
# ---------------------------------------------------------------------------


class TestFileStoreCountForRepo:
    def test_count_for_repo_returns_correct_count(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_changes(
            [_change("openai/openai-python"), _change("openai/openai-python")]
        )
        assert file_store.count_for_repo("openai/openai-python") == 2

    def test_count_for_repo_returns_zero_when_no_entries(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        assert file_store.count_for_repo("openai/openai-python") == 0

    def test_count_for_repo_returns_zero_for_unknown_repo(self, file_store):
        assert file_store.count_for_repo("unknown/repo") == 0

    def test_count_for_repo_counts_only_matching_repo(self, file_store):
        file_store.add_repo(
            WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.curated)
        )
        file_store.add_repo(
            WatchlistEntry(repo="fastapi/fastapi", source=WatchlistSource.curated)
        )
        file_store.add_changes([_change("openai/openai-python")])
        file_store.add_changes([_change("fastapi/fastapi"), _change("fastapi/fastapi")])
        assert file_store.count_for_repo("openai/openai-python") == 1
        assert file_store.count_for_repo("fastapi/fastapi") == 2


# ---------------------------------------------------------------------------
# FileStore — persistence across instances
# ---------------------------------------------------------------------------


def test_filestore_persists_across_instances(tmp_path):
    path = tmp_path / "store.json"
    s1 = FileStore(path)
    s1.add_repo(
        WatchlistEntry(repo="openai/openai-python", source=WatchlistSource.manual)
    )
    entry = _change("openai/openai-python")
    s1.add_changes([entry])

    s2 = FileStore(path)
    assert s2.get_repo("openai/openai-python") is not None
    assert s2.get_change_by_id(entry.id) is not None


# ---------------------------------------------------------------------------
# FileStore — last_pulse_at tracking
# ---------------------------------------------------------------------------


class TestFileStoreLastPulseAt:
    def test_get_last_pulse_at_returns_none_on_fresh_store(self, file_store):
        assert file_store.get_last_pulse_at() is None

    def test_set_last_pulse_at_stores_timestamp(self, file_store):
        dt = datetime(2026, 3, 30, 12, 0, 0, tzinfo=timezone.utc)
        file_store.set_last_pulse_at(dt)
        assert file_store.get_last_pulse_at() == dt

    def test_set_last_pulse_at_persists_across_reload(self, tmp_path):
        path = tmp_path / "store.json"
        dt = datetime(2026, 3, 30, 12, 0, 0, tzinfo=timezone.utc)

        s1 = FileStore(path)
        s1.set_last_pulse_at(dt)

        s2 = FileStore(path)
        assert s2.get_last_pulse_at() == dt

    def test_memory_store_get_returns_none(self):
        from src.store import MemoryStore

        store = MemoryStore()
        assert store.get_last_pulse_at() is None

    def test_memory_store_set_is_noop(self):
        from src.store import MemoryStore

        store = MemoryStore()
        dt = datetime(2026, 3, 30, 12, 0, 0, tzinfo=timezone.utc)
        store.set_last_pulse_at(dt)  # should not raise
        assert store.get_last_pulse_at() is None  # still None


# ---------------------------------------------------------------------------
# default_watchlist.json — format validation
# ---------------------------------------------------------------------------


def test_default_watchlist_repos_are_valid_format():
    data_path = Path(__file__).parent.parent / "src" / "data" / "default_watchlist.json"
    entries = json.loads(data_path.read_text())
    pattern = re.compile(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")
    for entry in entries:
        assert pattern.match(entry["repo"]), f"Invalid repo format: {entry['repo']!r}"
