"""Tests for src/cli.py — sync, watch, status commands."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from typer.testing import CliRunner

from src.cli import _format_relative_time, app
from src.config import AppConfig
from src.github_client import AuthError, RateLimitError, TimeoutError
from src.models import (
    Category,
    ChangeEntry,
    Confidence,
    DecisionFrame,
    Priority,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.store import FileStore

runner = CliRunner()


def _add_repo(store: FileStore, repo: str) -> None:
    store.add_repo(WatchlistEntry(repo=repo, source=WatchlistSource.manual))


def _add_change(store: FileStore, repo: str, title: str = "v1.0") -> None:
    store.add_changes(
        [
            ChangeEntry(
                repo=repo,
                source_type=SourceType.release,
                title=title,
                category=Category.feature,
                author="alice",
                timestamp=datetime.now(timezone.utc) - timedelta(hours=1),
                url=f"https://github.com/{repo}/releases/tag/v1.0",
            )
        ]
    )


def _patch_store(store: FileStore):
    """Return a context manager that makes _load_store() return *store*."""
    return patch("src.cli._load_store", return_value=store)


class TestSyncCommand:
    def test_sync_single_repo_success(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        releases = [
            {
                "id": 1,
                "tag_name": "v1.0.0",
                "name": "v1.0.0",
                "body": "First release",
                "author": {"login": "alice"},
                "published_at": "2026-02-01T10:00:00Z",
                "html_url": "https://github.com/owner/repo/releases/tag/v1.0.0",
            }
        ]
        prs: list = []

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=releases)),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=prs)),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 0
        assert "+" in result.output
        assert "1" in result.output

    def test_sync_single_repo_not_in_watchlist_exits_1(self, file_store: FileStore):
        store = file_store

        with (
            _patch_store(store),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync", "--repo", "nobody/norepo"])

        assert result.exit_code == 1
        assert "not in the watchlist" in result.output

    def test_sync_all_repos_bounded_concurrency(self, file_store: FileStore):
        store = file_store
        for i in range(3):
            _add_repo(store, f"owner/repo{i}")

        releases = [
            {
                "id": i,
                "tag_name": f"v1.{i}.0",
                "name": f"v1.{i}.0",
                "body": "Release",
                "author": {"login": "alice"},
                "published_at": "2026-02-01T10:00:00Z",
                "html_url": f"https://github.com/owner/repo{i}/releases/tag/v1.{i}.0",
            }
            for i in range(3)
        ]

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=releases)),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert "Synced" in result.output
        assert "3 repos" in result.output

    def test_sync_single_repo_exits_nonzero_on_rate_limit(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.sync.fetch_releases",
                new=AsyncMock(side_effect=RateLimitError("rate limit exceeded")),
            ),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "rate limit" in result.output.lower()

    def test_sync_single_repo_exits_nonzero_on_auth_error(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.sync.fetch_releases",
                new=AsyncMock(side_effect=AuthError("401 unauthorized")),
            ),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "401" in result.output

    def test_sync_exits_nonzero_on_rate_limit(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.sync.fetch_releases",
                new=AsyncMock(side_effect=RateLimitError("rate limit exceeded")),
            ),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "rate limit" in result.output.lower()

    def test_sync_exits_nonzero_on_auth_error(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.sync.fetch_releases",
                new=AsyncMock(side_effect=AuthError("401 unauthorized")),
            ),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "401" in result.output

    def test_sync_since_naive_date_normalized_to_utc(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        captured: list[datetime] = []

        async def _fake_sync(repo, since, store):
            captured.append(since)
            return 0

        with (
            _patch_store(store),
            patch("src.cli.sync_repo", new=_fake_sync),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(
                app, ["sync", "--repo", "owner/repo", "--since", "2026-02-01"]
            )

        assert result.exit_code == 0
        assert len(captured) == 1
        assert captured[0].tzinfo is not None
        assert captured[0].tzinfo == timezone.utc

    def test_sync_since_aware_datetime_unchanged(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        captured: list[datetime] = []

        async def _fake_sync(repo, since, store):
            captured.append(since)
            return 0

        with (
            _patch_store(store),
            patch("src.cli.sync_repo", new=_fake_sync),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(
                app,
                [
                    "sync",
                    "--repo",
                    "owner/repo",
                    "--since",
                    "2026-02-01T00:00:00+00:00",
                ],
            )

        assert result.exit_code == 0
        assert len(captured) == 1
        assert captured[0].tzinfo is not None
        assert captured[0].utcoffset().total_seconds() == 0

    def test_sync_single_repo_zero_entries_shows_warning(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 0
        assert "⚠" in result.output
        assert "0 entries" in result.output
        assert "too large or empty" in result.output

    def test_sync_single_repo_zero_entries_no_warning_when_since_provided(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(
                app, ["sync", "--repo", "owner/repo", "--since", "2026-01-01"]
            )

        assert result.exit_code == 0
        assert "⚠" not in result.output

    def test_sync_all_repos_zero_entries_shows_warning(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert "⚠" in result.output
        assert "0 entries" in result.output
        assert "too large or empty" in result.output

    def test_sync_all_repos_zero_entries_no_warning_when_since_provided(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync", "--since", "2026-01-01"])

        assert result.exit_code == 0
        assert "⚠" not in result.output

    def test_sync_single_repo_exits_on_timeout(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.sync.fetch_releases",
                new=AsyncMock(side_effect=TimeoutError("timed out")),
            ),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "timed out" in result.output.lower()

    def test_sync_batch_continues_after_timeout(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo1")
        _add_repo(store, "owner/repo2")

        call_count = 0

        async def _fake_fetch_releases(repo, since):
            nonlocal call_count
            call_count += 1
            if repo == "owner/repo1":
                raise TimeoutError("timed out")
            return []

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=_fake_fetch_releases),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert "Warning" in result.output
        assert "timed out" in result.output.lower()
        assert "Synced" in result.output
        # repo1 is retried 3 times (all fail) + repo2 succeeds on first try = 4 calls
        assert call_count == 4

    def test_sync_timeout_shows_friendly_error(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.cli.sync_repo",
                new=AsyncMock(side_effect=httpx.ReadTimeout("timed out")),
            ),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 1
        assert "--since" in result.output

    def test_sync_batch_retries_on_timeout_and_succeeds(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        call_count = 0

        async def _fake_sync_repo(repo, since, store_arg):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise httpx.ReadTimeout("timed out")
            return 3

        with (
            _patch_store(store),
            patch("src.cli.sync_repo", new=_fake_sync_repo),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert call_count == 2
        assert "owner/repo" in result.output
        assert "+3" in result.output

    def test_sync_batch_logs_error_when_all_retries_exhausted(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")

        call_count = 0

        async def _fake_sync_repo(repo, since, store_arg):
            nonlocal call_count
            call_count += 1
            raise httpx.ReadTimeout("timed out")

        with (
            _patch_store(store),
            patch("src.cli.sync_repo", new=_fake_sync_repo),
            patch("asyncio.sleep", new=AsyncMock()),
            patch("subprocess.run"),
        ):
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert call_count == 3
        assert "Warning" in result.output
        assert "timed out" in result.output.lower()


class TestPulseCommand:
    def test_pulse_empty_store_shows_hint(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with _patch_store(store):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        assert "No changes found" in result.output
        assert "changes sync" in result.output

    def test_pulse_empty_store_json_flag_returns_valid_json(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=AppConfig(model="openai/gpt-4o")),
            patch("src.cli.DEFAULT_CONFIG_PATH") as mock_cfg_path,
        ):
            mock_cfg_path.exists.return_value = True
            result = runner.invoke(app, ["pulse", "--json"])

        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert "frames" in payload
        assert payload["frames"] == []
        assert "meta" in payload

    def test_pulse_exits_nonzero_on_auth_error(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")

        with (
            _patch_store(store),
            patch(
                "src.cli.enrich_all",
                new=AsyncMock(side_effect=AuthError("401 unauthorized")),
            ),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 1
        assert "Error" in result.output
        assert "401" in result.output


class TestWatchCommands:
    def test_watch_add_persists_to_store(self, tmp_path: Path, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "add", "owner/newrepo"])

        assert result.exit_code == 0
        assert "Added owner/newrepo" in result.output

        reloaded = FileStore(tmp_path / "store.json")
        assert reloaded.get_repo("owner/newrepo") is not None

    def test_watch_add_invalid_format_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "add", "notaslash"])

        assert result.exit_code == 1
        assert "OWNER/REPO" in result.output or "not" in result.output

    def test_watch_rm_removes_repo(self, tmp_path: Path, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "rm", "owner/repo"])

        assert result.exit_code == 0
        assert "Removed owner/repo" in result.output

        reloaded = FileStore(tmp_path / "store.json")
        assert reloaded.get_repo("owner/repo") is None

    def test_watch_list_shows_never_for_unsynced(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "never" in result.output

    def test_watch_list_zero_entries_after_sync_shows_no_releases(
        self, file_store: FileStore
    ):
        store = file_store
        entry = WatchlistEntry(
            repo="owner/synced-no-releases",
            source=WatchlistSource.manual,
            last_synced_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        store.add_repo(entry)

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "no releases" in result.output

    def test_watch_list_zero_entries_never_synced_shows_plain_zero(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/never-synced")

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "no releases" not in result.output


class TestCallbackHint:
    def test_hint_shown_on_true_first_run_empty_store(self, tmp_path: Path):
        with (
            patch("src.cli.DEFAULT_CONFIG_PATH") as mock_config_path,
            patch("src.cli.DEFAULT_STORE_PATH", tmp_path / "store.json"),
        ):
            mock_config_path.exists.return_value = False
            result = runner.invoke(app, ["watch", "list"])

        assert "[hint]" in result.output
        assert "changes setup" in result.output

    def test_hint_suppressed_when_store_has_repos(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")

        with (
            patch("src.cli.DEFAULT_CONFIG_PATH") as mock_config_path,
            patch("src.cli.DEFAULT_STORE_PATH", tmp_path / "store.json"),
            _patch_store(store),
        ):
            mock_config_path.exists.return_value = False
            result = runner.invoke(app, ["watch", "list"])

        assert "[hint]" not in result.output

    def test_hint_suppressed_when_config_exists(self, tmp_path: Path):
        with (
            patch("src.cli.DEFAULT_CONFIG_PATH") as mock_config_path,
            patch("src.cli.DEFAULT_STORE_PATH", tmp_path / "store.json"),
        ):
            mock_config_path.exists.return_value = True
            result = runner.invoke(app, ["watch", "list"])

        assert "[hint]" not in result.output


class TestWatchListColumnFormat:
    def test_watch_list_repo_column_not_truncated(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "microsoft/semantic-kernel")

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "microsoft/semantic-kernel" in result.output

    def test_watch_list_sync_error_shown_inline_truncated(self, file_store: FileStore):
        store = file_store
        long_error = "Client error '422 Unprocessable Entity' for url 'https://api.github.com/repos/owner/repo/releases' — extra text to push it past sixty chars"
        entry = WatchlistEntry(
            repo="owner/errored-repo",
            source=WatchlistSource.manual,
            last_sync_error=long_error,
        )
        store.add_repo(entry)

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        # Error suffix must be present in Entries cell
        assert "sync failed" in result.output
        # The portion of the error beyond the 60-char truncation limit must not appear
        assert long_error[60:] not in result.output

    def test_watch_list_sync_error_no_extra_row(self, file_store: FileStore):
        store = file_store
        entry = WatchlistEntry(
            repo="owner/errored-repo",
            source=WatchlistSource.manual,
            last_sync_error="syncerr422",
        )
        store.add_repo(entry)

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        # The error string appears exactly once (inline in the Entries cell), not twice
        assert result.output.count("syncerr422") == 1


class TestWatchValidate:
    def test_watch_validate_reports_200(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        async def _fake_check_repo(repo: str):
            return (200, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "✓" in result.output
        assert "owner/repo" in result.output

    def test_watch_validate_reports_301(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/old-repo")

        async def _fake_check_repo(repo: str):
            return (301, "owner/new-repo")

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "⟳" in result.output
        assert "owner/new-repo" in result.output
        assert "redirected" in result.output

    def test_watch_validate_reports_404(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/gone-repo")

        async def _fake_check_repo(repo: str):
            return (404, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "✗" in result.output
        assert "not found" in result.output

    def test_watch_validate_summary_counts(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/ok-repo")
        _add_repo(store, "owner/moved-repo")
        _add_repo(store, "owner/gone-repo")

        responses = {
            "owner/ok-repo": (200, None),
            "owner/moved-repo": (301, "owner/new-moved-repo"),
            "owner/gone-repo": (404, None),
        }

        async def _fake_check_repo(repo: str):
            return responses[repo]

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "1 OK" in result.output
        assert "1 redirected" in result.output
        assert "1 not found" in result.output

    def test_watch_validate_shows_warn_for_sync_error(self, file_store: FileStore):
        store = file_store
        entry = WatchlistEntry(
            repo="owner/errored-repo",
            source=WatchlistSource.manual,
            last_sync_error="Client error '422 Unprocessable Entity' for url 'https://api.github.com'",
        )
        store.add_repo(entry)

        async def _fake_check_repo(repo: str):
            return (200, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "[warn] last sync failed:" in result.output

    def test_watch_validate_summary_includes_sync_warning_count(
        self, file_store: FileStore
    ):
        store = file_store
        entry_ok = WatchlistEntry(
            repo="owner/ok-repo",
            source=WatchlistSource.manual,
        )
        entry_warn = WatchlistEntry(
            repo="owner/errored-repo",
            source=WatchlistSource.manual,
            last_sync_error="some sync error",
        )
        store.add_repo(entry_ok)
        store.add_repo(entry_warn)

        async def _fake_check_repo(repo: str):
            return (200, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "2 OK" in result.output
        assert "1 with sync warnings" in result.output

    def test_watch_validate_no_sync_warning_in_summary_when_no_errors(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/clean-repo")

        async def _fake_check_repo(repo: str):
            return (200, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "sync warnings" not in result.output


class TestStatusCommand:
    def test_status_shows_entry_count(self, tmp_path: Path, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        for i in range(3):
            _add_change(store, "owner/repo", title=f"v1.{i}")

        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value=None),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value={})),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "3" in result.output

    def test_status_shows_rate_limit(self, tmp_path: Path, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        reset_ts = int(time.time()) + 42 * 60  # 42 minutes from now

        rate_data = {"limit": 5000, "remaining": 4823, "reset": reset_ts, "used": 177}

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value="ghp_test"),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value=rate_data)),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "4823 / 5000" in result.output
        assert "resets in" in result.output
        assert "min" in result.output

    def test_status_rate_limit_fetch_failure_silent(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value=None),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value={})),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "GitHub API" not in result.output

    def test_status_rate_limit_shows_hours_when_over_60_min(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        reset_ts = int(time.time()) + 2 * 3600  # 2 hours from now

        rate_data = {"limit": 5000, "remaining": 100, "reset": reset_ts, "used": 4900}

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value="ghp_test"),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value=rate_data)),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "100 / 5000" in result.output
        assert "hr" in result.output

    def test_status_forwards_token_to_fetch_rate_limit(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        config = AppConfig(store_path=tmp_path / "store.json")

        reset_ts = int(time.time()) + 60 * 60
        rate_data = {
            "limit": 5000,
            "remaining": 4999,
            "reset": reset_ts,
            "used": 1,
        }
        mock_fetch = AsyncMock(return_value=rate_data)

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value="ghp_test"),
            patch("src.cli.fetch_rate_limit", new=mock_fetch),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        mock_fetch.assert_called_once_with(token="ghp_test")
        assert "4999 / 5000" in result.output

    def test_status_labels_unauthenticated_when_no_token(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        config = AppConfig(store_path=tmp_path / "store.json")

        reset_ts = int(time.time()) + 60 * 60
        rate_data = {
            "limit": 60,
            "remaining": 60,
            "reset": reset_ts,
            "used": 0,
        }

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value=None),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value=rate_data)),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "(unauthenticated)" in result.output


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_frame(repo: str = "owner/repo", title: str = "v1.0") -> DecisionFrame:
    return DecisionFrame(
        id="frame-1",
        repo=repo,
        title=title,
        category=Category.feature,
        priority=Priority.act,
        tldr="A short summary",
        actions=["review"],
        confidence=Confidence.medium,
        tldr_method="heuristic",
        url=f"https://github.com/{repo}/releases/tag/v1.0",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        source_type=SourceType.release,
    )


# ---------------------------------------------------------------------------
# TestFormatRelativeTime
# ---------------------------------------------------------------------------


class TestFormatRelativeTime:
    def test_none_returns_never(self):
        assert _format_relative_time(None) == "never"

    def test_seconds_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(seconds=30)
        result = _format_relative_time(dt)
        assert result.endswith("s ago")

    def test_minutes_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(minutes=5)
        result = _format_relative_time(dt)
        assert result.endswith("m ago")

    def test_hours_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(hours=3)
        result = _format_relative_time(dt)
        assert result.endswith("h ago")

    def test_days_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(days=2)
        result = _format_relative_time(dt)
        assert result.endswith("d ago")

    def test_future_timestamp_returns_just_now(self):
        dt = datetime.now(timezone.utc) + timedelta(seconds=10)
        result = _format_relative_time(dt)
        assert result == "just now"


# ---------------------------------------------------------------------------
# TestResolveGithubToken
# ---------------------------------------------------------------------------


class TestResolveGithubToken:
    def test_resolve_token_via_subprocess_succeeds(
        self, file_store: FileStore, monkeypatch
    ):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        store = file_store
        _add_repo(store, "owner/repo")

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "ghp_testtoken\n"

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 0

    def test_resolve_token_via_subprocess_fails_shows_warning(
        self, file_store: FileStore, monkeypatch
    ):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        store = file_store
        _add_repo(store, "owner/repo")

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=AsyncMock(return_value=[])),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["sync", "--repo", "owner/repo"])

        assert result.exit_code == 0
        assert "[warn]" in result.output
        assert "rate-limited" in result.output


# ---------------------------------------------------------------------------
# TestLoadDefaultWatchlistIfEmpty
# ---------------------------------------------------------------------------


class TestLoadDefaultWatchlistIfEmpty:
    def test_loads_defaults_when_store_empty(
        self, tmp_path: Path, file_store: FileStore
    ):
        from src.cli import _load_default_watchlist_if_empty
        import json

        store = file_store
        default_data = [{"repo": "default/repo", "alias": "Default"}]
        fake_default = tmp_path / "default_watchlist.json"
        fake_default.write_text(json.dumps(default_data))

        with patch("src.cli._DEFAULT_WATCHLIST", fake_default):
            _load_default_watchlist_if_empty(store)

        assert store.get_repo("default/repo") is not None

    def test_skips_loading_when_file_missing(
        self, tmp_path: Path, file_store: FileStore
    ):
        from src.cli import _load_default_watchlist_if_empty

        store = file_store
        missing_path = tmp_path / "nonexistent.json"

        with patch("src.cli._DEFAULT_WATCHLIST", missing_path):
            _load_default_watchlist_if_empty(store)

        assert store.list_repos() == []

    def test_skips_loading_when_store_not_empty(
        self, tmp_path: Path, file_store: FileStore
    ):
        from src.cli import _load_default_watchlist_if_empty
        import json

        store = file_store
        _add_repo(store, "already/there")
        default_data = [{"repo": "should-not/be-added"}]
        fake_default = tmp_path / "default_watchlist.json"
        fake_default.write_text(json.dumps(default_data))

        with patch("src.cli._DEFAULT_WATCHLIST", fake_default):
            _load_default_watchlist_if_empty(store)

        assert store.get_repo("should-not/be-added") is None


# ---------------------------------------------------------------------------
# TestWatchRmNotFound
# ---------------------------------------------------------------------------


class TestWatchRmNotFound:
    def test_watch_rm_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "rm", "owner/nonexistent"])

        assert result.exit_code == 1
        assert "Not found" in result.output


# ---------------------------------------------------------------------------
# TestWatchValidateOther
# ---------------------------------------------------------------------------


class TestWatchValidateOther:
    def test_watch_validate_other_status_shown(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")

        async def _fake_check_repo(repo: str):
            return (500, None)

        with (
            _patch_store(store),
            patch("src.cli.check_repo", new=_fake_check_repo),
        ):
            result = runner.invoke(app, ["watch", "validate"])

        assert result.exit_code == 0
        assert "other" in result.output


# ---------------------------------------------------------------------------
# TestPulse
# ---------------------------------------------------------------------------


class TestPulse:
    def test_pulse_no_repos_exits_1(self, file_store: FileStore):
        store = file_store

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 1

    def test_pulse_invalid_category_exits_1(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")

        with _patch_store(store):
            result = runner.invoke(app, ["pulse", "--category", "notacategory"])

        assert result.exit_code == 1
        assert "unknown category" in result.output

    def test_pulse_no_changes_after_filter_exits_1(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")

        with _patch_store(store):
            result = runner.invoke(app, ["pulse", "--category", "bugfix"])

        assert result.exit_code == 1

    def test_pulse_with_since_filter(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="rendered output"),
        ):
            result = runner.invoke(
                app, ["pulse", "--since", "2025-01-01T00:00:00+00:00"]
            )

        assert result.exit_code == 0

    def test_pulse_success_renders_output(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="rendered output"),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        assert "rendered output" in result.output

    def test_pulse_json_flag(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value='{"changes":[]}'),
        ):
            result = runner.invoke(app, ["pulse", "--json"])

        assert result.exit_code == 0

    def test_pulse_plain_flag(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="plain output"),
        ):
            result = runner.invoke(app, ["pulse", "--plain"])

        assert result.exit_code == 0
        assert "plain output" in result.output

    def test_pulse_category_filter_feature(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo", title="feature entry")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="filtered output"),
        ):
            result = runner.invoke(app, ["pulse", "--category", "feature"])

        assert result.exit_code == 0

    def test_pulse_limit_bounds_entries_passed_to_enrich_all(
        self, file_store: FileStore
    ):
        """enrich_all receives at most urgent + limit act + limit review entries."""
        store = file_store
        _add_repo(store, "owner/repo")
        # Add 10 act entries (deprecation → Priority.act) and
        # 10 review entries (feature → Priority.review) — 20 total, limit=5.
        entries: list[ChangeEntry] = []
        for i in range(10):
            entries.append(
                ChangeEntry(
                    repo="owner/repo",
                    source_type=SourceType.release,
                    title=f"deprecation-{i}",
                    category=Category.deprecation,
                    author="alice",
                    timestamp=datetime.now(timezone.utc) - timedelta(hours=i + 10),
                    url=f"https://github.com/owner/repo/releases/tag/dep-{i}",
                )
            )
        for i in range(10):
            entries.append(
                ChangeEntry(
                    repo="owner/repo",
                    source_type=SourceType.release,
                    title=f"feature-{i}",
                    category=Category.feature,
                    author="alice",
                    timestamp=datetime.now(timezone.utc) - timedelta(hours=i + 20),
                    url=f"https://github.com/owner/repo/releases/tag/feat-{i}",
                )
            )
        store.add_changes(entries)
        frame = _make_frame()
        enrich_mock = AsyncMock(return_value=[frame])

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=enrich_mock),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            result = runner.invoke(app, ["pulse", "--limit", "5"])

        assert result.exit_code == 0
        # enrich_all should have been called with at most 0 urgent + 5 act + 5 review = 10
        called_entries = enrich_mock.call_args[0][0]
        assert len(called_entries) <= 10
        # Verify the entries contain the correct categories (5 deprecation act, 5 feature review)
        from src.priority import assign_priority as _ap

        act_count = sum(1 for e in called_entries if _ap(e) == Priority.act)
        review_count = sum(1 for e in called_entries if _ap(e) == Priority.review)
        assert act_count == 5
        assert review_count == 5

    def test_pulse_shows_llm_notice_when_model_unset(self, file_store: FileStore):
        """LLM-not-configured notice is printed after pulse output when model is empty."""
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="rendered output"),
            patch("src.cli.load_config", return_value=AppConfig(model=None)),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        assert "[hint]" in result.output
        assert "No LLM configured" in result.output
        assert "changes setup" in result.output
        assert "LLM unavailable" not in result.output

    def test_pulse_no_llm_notice_when_model_set(self, file_store: FileStore):
        """LLM-not-configured notice is NOT printed when a model is configured."""
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="rendered output"),
            patch(
                "src.cli.load_config",
                return_value=AppConfig(model="openai/gpt-4o"),
            ),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        assert "LLM unavailable" not in result.output

    def test_pulse_secondary_sort_breaking_change_before_other(
        self, file_store: FileStore
    ):
        """Within a priority bucket, breaking_change entries appear before feature entries."""
        store = file_store
        _add_repo(store, "owner/repo")
        base_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        entries = [
            # `feature` with a security keyword → lands in urgent bucket (newer timestamp)
            ChangeEntry(
                repo="owner/repo",
                source_type=SourceType.release,
                title="security patch",
                category=Category.feature,
                author="alice",
                timestamp=base_ts + timedelta(minutes=5),
                url="https://github.com/owner/repo/releases/tag/other",
            ),
            # `breaking_change` → lands in urgent bucket (older timestamp)
            ChangeEntry(
                repo="owner/repo",
                source_type=SourceType.release,
                title="breaking-entry",
                category=Category.breaking_change,
                author="alice",
                timestamp=base_ts,
                url="https://github.com/owner/repo/releases/tag/breaking",
            ),
        ]
        store.add_changes(entries)
        enrich_mock = AsyncMock(return_value=[])

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=enrich_mock),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        called_entries = enrich_mock.call_args[0][0]
        # Both entries land in urgent; breaking_change (weight 0) must precede other (weight 4)
        # even though the other entry has a newer timestamp.
        titles = [e.title for e in called_entries]
        assert "breaking-entry" in titles
        assert "security patch" in titles
        assert titles.index("breaking-entry") < titles.index("security patch")

    def test_pulse_no_llm_notice_with_json_flag(self, file_store: FileStore):
        """LLM-not-configured notice is suppressed when --json is passed."""
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value='{"changes":[]}'),
            patch("src.cli.load_config", return_value=AppConfig(model=None)),
        ):
            result = runner.invoke(app, ["pulse", "--json"])

        assert result.exit_code == 0
        assert "LLM unavailable" not in result.output


# ---------------------------------------------------------------------------
# TestPulseLastPulseAt — last_pulse_at window tracking
# ---------------------------------------------------------------------------


class TestPulseLastPulseAt:
    def test_pulse_uses_last_pulse_at_as_default_window(self, file_store: FileStore):
        """Entries older than last_pulse_at are excluded from the feed."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        recent_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="recent-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(minutes=30),
            url="https://github.com/owner/repo/releases/tag/recent",
        )
        old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="old-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(hours=48),
            url="https://github.com/owner/repo/releases/tag/old",
        )
        store.add_changes([recent_entry, old_entry])
        store.set_last_pulse_at(now - timedelta(hours=1))

        enrich_mock = AsyncMock(return_value=[])

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=enrich_mock),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        called_entries = enrich_mock.call_args[0][0]
        titles = [e.title for e in called_entries]
        assert "recent-change" in titles
        assert "old-change" not in titles

    def test_pulse_since_flag_overrides_last_pulse_at(self, file_store: FileStore):
        """--since overrides last_pulse_at and last_pulse_at is ignored."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="older-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(hours=48),
            url="https://github.com/owner/repo/releases/tag/older",
        )
        store.add_changes([old_entry])
        # last_pulse_at set to 1 hour ago would normally filter this out
        store.set_last_pulse_at(now - timedelta(hours=1))

        enrich_mock = AsyncMock(return_value=[])

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=enrich_mock),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            # --since 3 days ago includes the 48-hour-old entry
            since_str = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            result = runner.invoke(app, ["pulse", "--since", since_str])

        assert result.exit_code == 0
        called_entries = enrich_mock.call_args[0][0]
        titles = [e.title for e in called_entries]
        assert "older-change" in titles

    def test_pulse_json_flag_skips_last_pulse_at(self, file_store: FileStore):
        """--json bypasses last_pulse_at and returns all entries."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="old-json-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(hours=48),
            url="https://github.com/owner/repo/releases/tag/oldjson",
        )
        store.add_changes([old_entry])
        store.set_last_pulse_at(now - timedelta(hours=1))

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[])),
            patch("src.cli.render_pulse", return_value='{"frames":[],"meta":{}}'),
            patch("src.cli.load_config", return_value=AppConfig(model=None)),
        ):
            result = runner.invoke(app, ["pulse", "--json"])

        assert result.exit_code == 0
        # last_pulse_at must not have been updated (--json skips the write)
        assert store.get_last_pulse_at() == now - timedelta(hours=1)

    def test_pulse_cold_start_uses_default_since_days(self, file_store: FileStore):
        """With no last_pulse_at, pulse falls back to config.default_since_days."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        recent_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="within-window",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(days=3),
            url="https://github.com/owner/repo/releases/tag/recent",
        )
        very_old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="outside-window",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(days=30),
            url="https://github.com/owner/repo/releases/tag/old",
        )
        store.add_changes([recent_entry, very_old_entry])
        # No last_pulse_at set → cold start → uses default_since_days=7

        enrich_mock = AsyncMock(return_value=[])

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=enrich_mock),
            patch("src.cli.render_pulse", return_value="output"),
            patch(
                "src.cli.load_config",
                return_value=AppConfig(model=None, default_since_days=7),
            ),
        ):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        called_entries = enrich_mock.call_args[0][0]
        titles = [e.title for e in called_entries]
        assert "within-window" in titles
        assert "outside-window" not in titles

    def test_pulse_writes_last_pulse_at_after_successful_render(
        self, file_store: FileStore
    ):
        """After a successful pulse, store.get_last_pulse_at() returns a recent timestamp."""
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        before = datetime.now(timezone.utc)

        with (
            _patch_store(store),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            result = runner.invoke(app, ["pulse"])

        after = datetime.now(timezone.utc)
        assert result.exit_code == 0
        lpa = store.get_last_pulse_at()
        assert lpa is not None
        assert before <= lpa <= after

    def test_pulse_all_caught_up_exits_0_with_message(self, file_store: FileStore):
        """When store has entries but none postdate last_pulse_at, exits 0 with 'All caught up'."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="old-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(hours=48),
            url="https://github.com/owner/repo/releases/tag/old",
        )
        store.add_changes([old_entry])
        # Set cursor to 1 hour ago — the 48-hour-old entry is older than the cursor
        store.set_last_pulse_at(now - timedelta(hours=1))

        with _patch_store(store):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        assert "All caught up" in result.output
        assert "changes pulse --since" in result.output

    def test_pulse_all_caught_up_does_not_advance_cursor(self, file_store: FileStore):
        """last_pulse_at is NOT updated when the all-caught-up path is taken."""
        store = file_store
        _add_repo(store, "owner/repo")
        now = datetime.now(timezone.utc)

        old_entry = ChangeEntry(
            repo="owner/repo",
            source_type=SourceType.release,
            title="old-change",
            category=Category.feature,
            author="alice",
            timestamp=now - timedelta(hours=48),
            url="https://github.com/owner/repo/releases/tag/old",
        )
        store.add_changes([old_entry])
        original_cursor = now - timedelta(hours=1)
        store.set_last_pulse_at(original_cursor)

        with _patch_store(store):
            result = runner.invoke(app, ["pulse"])

        assert result.exit_code == 0
        # Cursor must remain unchanged
        assert store.get_last_pulse_at() == original_cursor


# ---------------------------------------------------------------------------
# TestResources
# ---------------------------------------------------------------------------


class TestResources:
    def test_resources_entry_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["resources", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_resources_none_found_shows_message(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        with (
            _patch_store(store),
            patch("src.cli.discover_resources", new=AsyncMock(return_value=[])),
        ):
            result = runner.invoke(app, ["resources", entry.id])

        assert result.exit_code == 0
        assert "No resources found" in result.output

    def test_resources_found_shows_label_and_url(self, file_store: FileStore):
        from src.resources import Resource

        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        fake_resource = Resource(label="Docs", url="https://example.com/docs")

        with (
            _patch_store(store),
            patch(
                "src.cli.discover_resources",
                new=AsyncMock(return_value=[fake_resource]),
            ),
        ):
            result = runner.invoke(app, ["resources", entry.id])

        assert result.exit_code == 0
        assert "Docs" in result.output
        assert "https://example.com/docs" in result.output


# ---------------------------------------------------------------------------
# TestOpen
# ---------------------------------------------------------------------------


class TestOpen:
    def test_open_entry_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["open", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_open_launches_url(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        with (
            _patch_store(store),
            patch("typer.launch") as mock_launch,
        ):
            result = runner.invoke(app, ["open", entry.id])

        assert result.exit_code == 0
        mock_launch.assert_called_once_with(entry.url)


# ---------------------------------------------------------------------------
# TestIssue
# ---------------------------------------------------------------------------


class TestIssue:
    def test_issue_entry_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["issue", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_issue_aborted_when_not_confirmed(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        with (
            _patch_store(store),
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("A summary", Confidence.medium)),
            ),
            patch("src.cli.load_config", return_value=AppConfig()),
        ):
            result = runner.invoke(app, ["issue", entry.id], input="n\n")

        assert result.exit_code == 0
        assert "Aborted" in result.output

    def test_issue_gh_cli_error_exits_1(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "gh: error creating issue"

        with (
            _patch_store(store),
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("A summary", Confidence.medium)),
            ),
            patch("src.cli.load_config", return_value=AppConfig()),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["issue", entry.id], input="y\n")

        assert result.exit_code == 1
        assert "Error" in result.output

    def test_issue_success_creates_issue_and_stores_url(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "https://github.com/owner/repo/issues/1\n"

        with (
            _patch_store(store),
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("A summary", Confidence.medium)),
            ),
            patch("src.cli.load_config", return_value=AppConfig()),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["issue", entry.id], input="y\n")

        assert result.exit_code == 0
        assert "https://github.com/owner/repo/issues/1" in result.output

    def test_issue_unexpected_output_shows_warning(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "not-a-url\n"

        with (
            _patch_store(store),
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("A summary", Confidence.medium)),
            ),
            patch("src.cli.load_config", return_value=AppConfig()),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["issue", entry.id], input="y\n")

        assert result.exit_code == 0
        assert "Warning" in result.output


# ---------------------------------------------------------------------------
# TestCheck
# ---------------------------------------------------------------------------


class TestCheck:
    def test_check_entry_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["check", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_check_no_imports_found(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/mypackage")
        _add_change(store, "owner/mypackage")
        entry = store.query_changes()[0]

        with (
            _patch_store(store),
            patch("src.cli.Path") as mock_path_cls,
        ):
            mock_cwd = MagicMock()
            mock_cwd.rglob.return_value = []
            mock_path_cls.return_value = mock_cwd
            result = runner.invoke(app, ["check", entry.id])

        assert result.exit_code == 0
        assert "No imports of" in result.output

    def test_check_finds_imports(self, tmp_path: Path, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/mypackage")
        _add_change(store, "owner/mypackage")
        entry = store.query_changes()[0]

        fake_py = tmp_path / "sample.py"
        fake_py.write_text("import mypackage\n")

        with (
            _patch_store(store),
            patch("src.cli.Path") as mock_path_cls,
        ):
            mock_cwd = MagicMock()
            mock_cwd.rglob.return_value = [fake_py]
            mock_path_cls.return_value = mock_cwd
            result = runner.invoke(app, ["check", entry.id])

        assert result.exit_code == 0
        assert "sample.py" in result.output or "mypackage" in result.output


# ---------------------------------------------------------------------------
# TestSecurityCommand
# ---------------------------------------------------------------------------


class TestSecurityCommand:
    def test_security_entry_not_found_exits_1(self, file_store: FileStore):
        store = file_store

        with _patch_store(store):
            result = runner.invoke(app, ["security", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_security_gh_not_installed_exits_1(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        with (
            _patch_store(store),
            patch("subprocess.run", side_effect=FileNotFoundError),
        ):
            result = runner.invoke(app, ["security", entry.id])

        assert result.exit_code == 1
        assert "gh CLI is not installed" in result.output

    def test_security_gh_returncode_nonzero_exits_1(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "API error"

        with (
            _patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["security", entry.id])

        assert result.exit_code == 1
        assert "Error querying advisories" in result.output

    def test_security_stdout_none_exits_1_with_message(self, file_store: FileStore):
        """Windows crash: stdout=None triggers TypeError — must exit 1 gracefully."""
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = None

        with (
            _patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["security", entry.id])

        assert result.exit_code == 1
        assert "could not parse" in result.output

    def test_security_no_advisories_shows_message(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "[]"

        with (
            _patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["security", entry.id])

        assert result.exit_code == 0
        assert "No known advisories" in result.output

    def test_security_advisories_shown(self, file_store: FileStore):
        import json

        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        entry = store.query_changes()[0]

        advisories = [
            {
                "ghsa_id": "GHSA-1234-5678-abcd",
                "severity": "high",
                "summary": "A critical vulnerability",
            }
        ]

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps(advisories)

        with (
            _patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["security", entry.id])

        assert result.exit_code == 0
        assert "GHSA-1234-5678-abcd" in result.output
        assert "high" in result.output
        assert "A critical vulnerability" in result.output


# ---------------------------------------------------------------------------
# TestSyncBatchGenericError
# ---------------------------------------------------------------------------


class TestSyncBatchGenericError:
    def test_sync_batch_logs_generic_exception_and_continues(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo1")
        _add_repo(store, "owner/repo2")

        call_count = 0

        async def _fake_fetch_releases(repo, since):
            nonlocal call_count
            call_count += 1
            if repo == "owner/repo1":
                raise ValueError("unexpected boom")
            return []

        with (
            _patch_store(store),
            patch("src.sync.fetch_releases", new=_fake_fetch_releases),
            patch("src.sync.fetch_merged_prs", new=AsyncMock(return_value=[])),
            patch("subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = runner.invoke(app, ["sync"])

        assert result.exit_code == 0
        assert call_count == 2


# ---------------------------------------------------------------------------
# TestPulseSinceNaive
# ---------------------------------------------------------------------------


class TestPulseSinceNaive:
    def test_pulse_since_naive_date_normalized_to_utc(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        frame = _make_frame()

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch("src.cli.enrich_all", new=AsyncMock(return_value=[frame])),
            patch("src.cli.render_pulse", return_value="output"),
        ):
            result = runner.invoke(app, ["pulse", "--since", "2025-01-01"])

        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# TestCheckOsError
# ---------------------------------------------------------------------------


class TestCheckOsError:
    def test_check_oserror_on_file_read_is_skipped(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/mypackage")
        _add_change(store, "owner/mypackage")
        entry = store.query_changes()[0]

        bad_file = MagicMock()
        bad_file.__str__ = lambda self: "bad.py"
        bad_file.read_text = MagicMock(side_effect=OSError("permission denied"))

        with (
            _patch_store(store),
            patch("src.cli.Path") as mock_path_cls,
        ):
            mock_cwd = MagicMock()
            mock_cwd.rglob.return_value = [bad_file]
            mock_path_cls.return_value = mock_cwd
            result = runner.invoke(app, ["check", entry.id])

        assert result.exit_code == 0
        assert "No imports of" in result.output


# ---------------------------------------------------------------------------
# TestDepsCommand
# ---------------------------------------------------------------------------


class TestDepsCommand:
    def test_deps_sbom_gh_cli_not_found_exits_1(self, file_store: FileStore):
        from src.deps import SbomFetchError

        store = file_store

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch(
                "src.cli.build_dep_pulse",
                new=AsyncMock(side_effect=SbomFetchError("gh CLI not found something")),
            ),
        ):
            result = runner.invoke(app, ["deps", "owner/repo"])

        assert result.exit_code == 1
        assert "gh CLI not found" in result.output

    def test_deps_sbom_generic_error_exits_1(self, file_store: FileStore):
        from src.deps import SbomFetchError

        store = file_store

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch(
                "src.cli.build_dep_pulse",
                new=AsyncMock(side_effect=SbomFetchError("network timeout")),
            ),
        ):
            result = runner.invoke(app, ["deps", "owner/repo"])

        assert result.exit_code == 1
        assert "could not fetch SBOM" in result.output

    def test_deps_no_matched_deps_shows_hint(self, file_store: FileStore):
        from src.deps import DepPulseResult

        store = file_store

        fake_result = DepPulseResult(
            target_repo="owner/repo",
            total_deps=10,
            matched_deps=0,
            unmatched_deps=10,
            frames=[],
            untracked=[],
            ecosystem_filter=None,
            watched_repos=[],
        )

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch("src.cli.build_dep_pulse", new=AsyncMock(return_value=fake_result)),
        ):
            result = runner.invoke(app, ["deps", "owner/repo"])

        assert result.exit_code == 0
        assert "No tracked dependencies found" in result.output

    def test_deps_with_frames_shows_changes(self, file_store: FileStore):
        from src.deps import DepPulseResult

        store = file_store
        frame = _make_frame()

        fake_result = DepPulseResult(
            target_repo="owner/repo",
            total_deps=5,
            matched_deps=1,
            unmatched_deps=4,
            frames=[frame],
            untracked=[],
            ecosystem_filter=None,
            watched_repos=[],
        )

        with (
            _patch_store(store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch("src.cli.build_dep_pulse", new=AsyncMock(return_value=fake_result)),
        ):
            result = runner.invoke(app, ["deps", "owner/repo"])

        assert result.exit_code == 0
        assert "Act" in result.output or "v1.0" in result.output

    def test_deps_since_help_text_is_contiguous(self):
        result = runner.invoke(app, ["deps", "--help"])
        assert result.exit_code == 0
        assert "Defaults to 90 days ago" in result.output


class TestSetupCommand:
    def test_setup_detects_github_token_env(
        self, tmp_path: Path, file_store: FileStore
    ):
        """GITHUB_TOKEN in environment → step 1 prints 'Found GitHub token in environment'."""
        store = file_store
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_envtoken"}),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli.save_config"),
            patch("src.cli._load_store", return_value=store),
            patch("httpx.Client") as mock_client_cls,
        ):
            mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                httpx.ConnectError("refused")
            )
            result = runner.invoke(app, ["setup", "--no-sync"], input="0\n")

        assert result.exit_code == 0
        assert "Found GitHub token in environment" in result.output

    def test_setup_gh_cli_fallback(self, tmp_path: Path, file_store: FileStore):
        """GITHUB_TOKEN unset, gh auth token succeeds → 'Found token via gh CLI'."""
        store = file_store
        config = AppConfig(store_path=tmp_path / "store.json")

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "ghp_clitoken\n"

        env_without_token = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        with (
            patch.dict(os.environ, env_without_token, clear=True),
            patch("subprocess.run", return_value=mock_proc),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli.save_config"),
            patch("src.cli._load_store", return_value=store),
            patch("httpx.Client") as mock_client_cls,
        ):
            mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                httpx.ConnectError("refused")
            )
            result = runner.invoke(app, ["setup", "--no-sync"], input="0\n")

        assert result.exit_code == 0
        assert "Found token via gh CLI" in result.output

    def test_setup_ollama_not_reachable_skips_gracefully(
        self, tmp_path: Path, file_store: FileStore
    ):
        """Ollama connection refused → wizard continues and shows model list without Ollama options."""
        store = file_store
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            patch.dict(
                os.environ,
                {
                    "GITHUB_TOKEN": "ghp_test",
                    "OPENAI_API_KEY": "",
                    "ANTHROPIC_API_KEY": "",
                },
            ),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli.save_config"),
            patch("src.cli._load_store", return_value=store),
            patch("httpx.Client") as mock_client_cls,
        ):
            mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                httpx.ConnectError("Connection refused")
            )
            result = runner.invoke(app, ["setup", "--no-sync"], input="0\n")

        assert result.exit_code == 0
        assert "Available LLM models" in result.output
        assert "ollama/" not in result.output

    def test_setup_no_sync_flag_skips_step3(
        self, tmp_path: Path, file_store: FileStore
    ):
        """--no-sync flag → sync_repo is never called."""
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_test"}),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli.save_config"),
            patch("src.cli._load_store", return_value=store),
            patch("httpx.Client") as mock_client_cls,
            patch("src.cli.sync_repo", new=AsyncMock()) as mock_sync,
        ):
            mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                httpx.ConnectError("refused")
            )
            result = runner.invoke(app, ["setup", "--no-sync"], input="0\n")

        assert result.exit_code == 0
        mock_sync.assert_not_called()

    def test_setup_idempotent_preserves_store(
        self, tmp_path: Path, file_store: FileStore
    ):
        """Running setup twice leaves the store contents unchanged."""
        store = file_store
        _add_repo(store, "owner/repo1")
        _add_repo(store, "owner/repo2")
        config = AppConfig(store_path=tmp_path / "store.json")

        for _ in range(2):
            with (
                patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_test"}),
                patch("src.cli.load_config", return_value=config),
                patch("src.cli.save_config"),
                patch("src.cli._load_store", return_value=store),
                patch("httpx.Client") as mock_client_cls,
            ):
                mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                    httpx.ConnectError("refused")
                )
                result = runner.invoke(app, ["setup", "--no-sync"], input="0\n")
            assert result.exit_code == 0

        reloaded = FileStore(tmp_path / "store.json")
        repos = {e.repo for e in reloaded.list_repos()}
        assert "owner/repo1" in repos
        assert "owner/repo2" in repos

    def test_setup_prints_per_repo_progress_on_success(
        self, tmp_path: Path, file_store: FileStore
    ):
        """Successful sync prints '✓ owner/repo  (N entries)' for each repo."""
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_test"}),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli.save_config"),
            patch("src.cli._load_store", return_value=store),
            patch("src.cli._load_default_watchlist_if_empty"),
            patch("httpx.Client") as mock_client_cls,
            patch("src.cli.sync_repo", new=AsyncMock(return_value=0)),
        ):
            mock_client_cls.return_value.__enter__.return_value.get.side_effect = (
                httpx.ConnectError("refused")
            )
            result = runner.invoke(app, ["setup"], input="0\n")

        assert result.exit_code == 0
        assert "owner/repo" in result.output
        assert "(0 entries)" in result.output


class TestWatchListSyncError:
    def test_watch_list_shows_sync_failed_when_error_set(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        store.update_sync_error(
            "owner/repo",
            "connection refused",
            datetime(2026, 2, 1, tzinfo=timezone.utc),
        )

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "sync failed" in result.output

    def test_watch_list_shows_error_message_as_dim_row(self, file_store: FileStore):
        store = file_store
        _add_repo(store, "owner/repo")
        store.update_sync_error(
            "owner/repo",
            "connection refused",
            datetime(2026, 2, 1, tzinfo=timezone.utc),
        )

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "connection refused" in result.output

    def test_watch_list_no_error_indicator_after_successful_sync(
        self, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")
        store.update_sync_error(
            "owner/repo",
            "some error",
            datetime(2026, 2, 1, tzinfo=timezone.utc),
        )
        # Simulate successful sync clears the error
        store.update_last_synced_at(
            "owner/repo", datetime(2026, 2, 2, tzinfo=timezone.utc)
        )

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "sync failed" not in result.output

    def test_watch_list_no_error_indicator_when_count_positive(
        self, file_store: FileStore
    ):
        """When count > 0 even with last_sync_error set, show count normally.

        This represents a transient state where entries exist from a previous
        successful sync but the most recent sync attempt failed.
        """
        store = file_store
        _add_repo(store, "owner/repo")
        _add_change(store, "owner/repo")
        # Simulate a subsequent failed sync (entries still present from the prior success)
        store.update_sync_error(
            "owner/repo",
            "stale error",
            datetime(2026, 2, 1, tzinfo=timezone.utc),
        )

        with _patch_store(store):
            result = runner.invoke(app, ["watch", "list"])

        assert result.exit_code == 0
        assert "sync failed" not in result.output
        assert "1" in result.output


class TestStatusSyncErrorFooter:
    def test_status_shows_footer_when_repos_have_sync_errors(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")
        store.update_sync_error(
            "owner/repo",
            "connection refused",
            datetime(2026, 2, 1, tzinfo=timezone.utc),
        )
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value=None),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value={})),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "failed last sync" in result.output
        assert "changes sync" in result.output

    def test_status_no_footer_when_no_sync_errors(
        self, tmp_path: Path, file_store: FileStore
    ):
        store = file_store
        _add_repo(store, "owner/repo")
        config = AppConfig(store_path=tmp_path / "store.json")

        with (
            _patch_store(store),
            patch("src.cli.load_config", return_value=config),
            patch("src.cli._resolve_github_token", return_value=None),
            patch("src.cli.fetch_rate_limit", new=AsyncMock(return_value={})),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "failed last sync" not in result.output
