from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.models import (
    AddWatchlistRequest,
    Category,
    ChangeEntry,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)


# ---------------------------------------------------------------------------
# Enum sanity checks
# ---------------------------------------------------------------------------


class TestEnums:
    def test_watchlist_source_values(self):
        assert set(WatchlistSource) == {
            WatchlistSource.manual,
            WatchlistSource.curated,
            WatchlistSource.dependency_scan,
        }

    def test_source_type_values(self):
        assert set(SourceType) == {SourceType.release, SourceType.pull_request}

    def test_category_values(self):
        assert set(Category) == {
            Category.feature,
            Category.bugfix,
            Category.breaking_change,
            Category.deprecation,
            Category.other,
        }


# ---------------------------------------------------------------------------
# WatchlistEntry
# ---------------------------------------------------------------------------


class TestWatchlistEntry:
    def test_minimal_creation(self):
        entry = WatchlistEntry(
            repo="octocat/hello-world", source=WatchlistSource.manual
        )
        assert entry.repo == "octocat/hello-world"
        assert entry.source == WatchlistSource.manual
        assert entry.alias is None

    def test_with_alias(self):
        entry = WatchlistEntry(
            repo="octocat/hello-world",
            alias="Hello World",
            source=WatchlistSource.curated,
        )
        assert entry.alias == "Hello World"

    def test_added_at_defaults_to_utc_now(self):
        before = datetime.now(timezone.utc)
        entry = WatchlistEntry(repo="a/b", source=WatchlistSource.manual)
        after = datetime.now(timezone.utc)
        assert before <= entry.added_at <= after

    def test_repo_must_contain_slash(self):
        with pytest.raises(ValidationError):
            WatchlistEntry(repo="no-slash", source=WatchlistSource.manual)

    def test_repo_must_not_start_with_slash(self):
        with pytest.raises(ValidationError):
            WatchlistEntry(repo="/owner/repo", source=WatchlistSource.manual)

    def test_source_accepts_string_alias(self):
        entry = WatchlistEntry(repo="a/b", source=WatchlistSource.curated)
        assert entry.source == WatchlistSource.curated

    def test_equality(self):
        ts = datetime(2025, 1, 1, tzinfo=timezone.utc)
        a = WatchlistEntry(repo="a/b", source=WatchlistSource.manual, added_at=ts)
        b = WatchlistEntry(repo="a/b", source=WatchlistSource.manual, added_at=ts)
        assert a == b


# ---------------------------------------------------------------------------
# ChangeEntry
# ---------------------------------------------------------------------------


class TestChangeEntry:
    def _minimal(self, **overrides) -> ChangeEntry:
        return ChangeEntry(
            repo=overrides.get("repo", "octocat/hello-world"),  # type: ignore[arg-type]
            source_type=overrides.get("source_type", SourceType.release),  # type: ignore[arg-type]
            title=overrides.get("title", "v1.0.0"),  # type: ignore[arg-type]
            category=overrides.get("category", Category.feature),  # type: ignore[arg-type]
            author=overrides.get("author", "octocat"),  # type: ignore[arg-type]
            timestamp=overrides.get(
                "timestamp", datetime(2025, 6, 1, tzinfo=timezone.utc)
            ),  # type: ignore[arg-type]
            url=overrides.get(
                "url", "https://github.com/octocat/hello-world/releases/tag/v1.0.0"
            ),  # type: ignore[arg-type]
            **{
                k: v
                for k, v in overrides.items()
                if k in ("id", "description", "metadata")
            },
        )

    def test_minimal_creation(self):
        entry = self._minimal()
        assert entry.repo == "octocat/hello-world"
        assert entry.source_type == SourceType.release
        assert entry.title == "v1.0.0"
        assert entry.category == Category.feature
        assert entry.author == "octocat"
        assert entry.description is None
        assert entry.metadata == {}

    def test_id_is_auto_generated_uuid(self):
        a = self._minimal()
        b = self._minimal()
        assert a.id != b.id
        assert len(a.id) == 36  # UUID4 string length

    def test_explicit_id_is_preserved(self):
        entry = self._minimal(id="fixed-id")
        assert entry.id == "fixed-id"

    def test_description_field(self):
        entry = self._minimal(description="Bug fixes and improvements.")
        assert entry.description == "Bug fixes and improvements."

    def test_metadata_field(self):
        entry = self._minimal(metadata={"tag_name": "v1.0.0"})
        assert entry.metadata["tag_name"] == "v1.0.0"

    def test_all_source_types_accepted(self):
        for st in SourceType:
            entry = self._minimal(source_type=st)
            assert entry.source_type == st

    def test_all_categories_accepted(self):
        for cat in Category:
            entry = self._minimal(category=cat)
            assert entry.category == cat

    def test_equality_same_id(self):
        a = self._minimal(id="xyz")
        b = self._minimal(id="xyz", title="different title")
        assert a.id == b.id


# ---------------------------------------------------------------------------
# AddWatchlistRequest
# ---------------------------------------------------------------------------


class TestAddWatchlistRequest:
    def test_minimal(self):
        req = AddWatchlistRequest(repo="owner/name")
        assert req.repo == "owner/name"
        assert req.alias is None

    def test_with_alias(self):
        req = AddWatchlistRequest(repo="owner/name", alias="Friendly Name")
        assert req.alias == "Friendly Name"

    def test_invalid_repo_raises(self):
        with pytest.raises(ValidationError):
            AddWatchlistRequest(repo="no-slash")
