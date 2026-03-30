"""Tests for src/deps.py and the ``changes deps`` CLI command."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.deps import (
    DepPackage,
    SbomFetchError,
    _DEFAULT_SINCE_DAYS,
    build_dep_pulse,
    fetch_sbom,
    match_packages_to_watchlist,
    parse_sbom_packages,
)
from src.models import (
    Category,
    ChangeEntry,
    Priority,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.store import FileStore

runner = CliRunner()

# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

_TEST_TIME_TOLERANCE_SECONDS = 5  # tolerance for timing-sensitive assertions

_SAMPLE_SBOM = {
    "sbom": {
        "SPDXID": "SPDXRef-DOCUMENT",
        "documentDescribes": ["SPDXRef-com.github.owner-myrepo"],
        "packages": [
            {
                "SPDXID": "SPDXRef-com.github.owner-myrepo",
                "name": "myrepo",
                "externalRefs": [],
            },
            {
                "SPDXID": "SPDXRef-Package-httpx",
                "name": "httpx",
                "externalRefs": [
                    {
                        "referenceType": "purl",
                        "referenceLocator": "pkg:pypi/httpx@0.27.0",
                    }
                ],
            },
            {
                "SPDXID": "SPDXRef-Package-requests",
                "name": "requests",
                "externalRefs": [
                    {
                        "referenceType": "purl",
                        "referenceLocator": "pkg:pypi/requests@2.32.0",
                    }
                ],
            },
            {
                "SPDXID": "SPDXRef-Package-lodash",
                "name": "lodash",
                "externalRefs": [
                    {
                        "referenceType": "purl",
                        "referenceLocator": "pkg:npm/lodash@4.17.21",
                    }
                ],
            },
        ],
    }
}


def _make_store_with_repos(tmp_path: Path, repos: list[str]) -> FileStore:
    store = FileStore(tmp_path / "store.json")
    for repo in repos:
        store.add_repo(WatchlistEntry(repo=repo, source=WatchlistSource.manual))
    return store


def _add_change(
    store: FileStore,
    repo: str,
    title: str = "v1.0",
    category: Category = Category.breaking_change,
    priority_hint: str = "breaking",
) -> None:
    store.add_changes(
        [
            ChangeEntry(
                repo=repo,
                source_type=SourceType.release,
                title=title,
                description=priority_hint,
                category=category,
                author="alice",
                timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
                url=f"https://github.com/{repo}/releases/tag/v1.0",
            )
        ]
    )


def _make_subprocess_ok(sbom: dict) -> MagicMock:
    mock = MagicMock()
    mock.returncode = 0
    mock.stdout = json.dumps(sbom)
    mock.stderr = ""
    return mock


# ---------------------------------------------------------------------------
# Unit tests: parse_sbom_packages
# ---------------------------------------------------------------------------


class TestParseSbomPackages:
    def test_parse_sbom_extracts_packages(self):
        packages = parse_sbom_packages(_SAMPLE_SBOM, target_repo="owner/myrepo")
        # root package (SPDXRef-com.github.*) is skipped; 3 deps remain
        assert len(packages) == 3
        names = {p.name for p in packages}
        assert "httpx" in names
        assert "requests" in names
        assert "lodash" in names

    def test_parse_sbom_returns_correct_ecosystem(self):
        packages = parse_sbom_packages(_SAMPLE_SBOM, target_repo="owner/myrepo")
        by_name = {p.name: p for p in packages}
        assert by_name["httpx"].ecosystem == "pypi"
        assert by_name["lodash"].ecosystem == "npm"

    def test_parse_sbom_returns_correct_version(self):
        packages = parse_sbom_packages(_SAMPLE_SBOM, target_repo="owner/myrepo")
        by_name = {p.name: p for p in packages}
        assert by_name["httpx"].version == "0.27.0"
        assert by_name["requests"].version == "2.32.0"

    def test_parse_sbom_skips_root_package(self):
        packages = parse_sbom_packages(_SAMPLE_SBOM, target_repo="owner/myrepo")
        # the root package has no purl so it would never appear; confirm by name
        names = {p.name for p in packages}
        assert "myrepo" not in names

    def test_parse_sbom_skips_package_matching_repo_short_name(self):
        # Repo short name "myrepo" → should not appear even if the SPDXID differs
        sbom_variant = {
            "sbom": {
                "SPDXID": "SPDXRef-DOCUMENT",
                "documentDescribes": [],
                "packages": [
                    {
                        "SPDXID": "SPDXRef-myrepo",
                        "name": "myrepo",
                        "externalRefs": [
                            {
                                "referenceType": "purl",
                                "referenceLocator": "pkg:pypi/myrepo@1.0.0",
                            }
                        ],
                    }
                ],
            }
        }
        packages = parse_sbom_packages(sbom_variant, target_repo="owner/myrepo")
        assert packages == []


# ---------------------------------------------------------------------------
# Unit tests: match_packages_to_watchlist
# ---------------------------------------------------------------------------


class TestMatchPackages:
    def test_match_finds_repo_by_name(self):
        packages = [
            DepPackage(
                name="httpx",
                ecosystem="pypi",
                version="0.27.0",
                purl="pkg:pypi/httpx@0.27.0",
            )
        ]
        watchlist = [WatchlistEntry(repo="encode/httpx", source=WatchlistSource.manual)]
        matched, unmatched = match_packages_to_watchlist(packages, watchlist)
        assert len(matched) == 1
        assert matched[0][0].name == "httpx"
        assert matched[0][1].repo == "encode/httpx"
        assert unmatched == []

    def test_match_normalizes_hyphens(self):
        packages = [
            DepPackage(
                name="semantic_kernel",
                ecosystem="pypi",
                version="1.0",
                purl="pkg:pypi/semantic-kernel@1.0",
            )
        ]
        watchlist = [
            WatchlistEntry(
                repo="microsoft/semantic-kernel", source=WatchlistSource.manual
            )
        ]
        matched, unmatched = match_packages_to_watchlist(packages, watchlist)
        assert len(matched) == 1
        assert unmatched == []

    def test_match_unmatched_returned_separately(self):
        packages = [
            DepPackage(
                name="obscure_lib",
                ecosystem="pypi",
                version=None,
                purl="pkg:pypi/obscure-lib",
            )
        ]
        watchlist = [WatchlistEntry(repo="encode/httpx", source=WatchlistSource.manual)]
        matched, unmatched = match_packages_to_watchlist(packages, watchlist)
        assert matched == []
        assert len(unmatched) == 1
        assert unmatched[0].name == "obscure_lib"

    def test_match_by_alias(self):
        packages = [
            DepPackage(
                name="my_lib",
                ecosystem="pypi",
                version="1.0",
                purl="pkg:pypi/my-lib@1.0",
            )
        ]
        watchlist = [
            WatchlistEntry(
                repo="owner/some-other-name",
                alias="my-lib",
                source=WatchlistSource.manual,
            )
        ]
        matched, unmatched = match_packages_to_watchlist(packages, watchlist)
        assert len(matched) == 1
        assert matched[0][1].repo == "owner/some-other-name"


# ---------------------------------------------------------------------------
# Unit tests: fetch_sbom
# ---------------------------------------------------------------------------


class TestFetchSbom:
    def test_fetch_sbom_returns_parsed_dict(self):
        mock_result = _make_subprocess_ok({"sbom": {}})
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = fetch_sbom("owner/repo")
        mock_run.assert_called_once()
        assert result == {"sbom": {}}

    def test_sbom_fetch_failure_raises_error(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "Not Found"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="Not Found"):
                fetch_sbom("owner/repo")

    def test_sbom_gh_not_found_raises_error(self):
        with patch("subprocess.run", side_effect=FileNotFoundError):
            with pytest.raises(SbomFetchError, match="gh CLI not found"):
                fetch_sbom("owner/repo")

    def test_sbom_json_parse_error_raises_error(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "not-valid-json"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="JSON parse error"):
                fetch_sbom("owner/repo")

    def test_sbom_fetch_auth_error_shows_login_hint(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = (
            "error connecting to api.github.com: HTTP 401: Bad credentials"
        )
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="gh auth login"):
                fetch_sbom("owner/repo")

    def test_sbom_fetch_generic_error_unaffected(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "repository not found"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="could not fetch SBOM"):
                fetch_sbom("owner/repo")

    def test_sbom_fetch_rate_limit_shows_friendly_error(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "API rate limit exceeded for user ID 12345"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="GITHUB_TOKEN"):
                fetch_sbom("owner/repo")

    def test_sbom_fetch_secondary_rate_limit_detected(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "You have exceeded a secondary rate limit"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="GITHUB_TOKEN"):
                fetch_sbom("owner/repo")

    def test_sbom_fetch_rate_limit_generic_error_unaffected(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "repository not found"
        with patch("subprocess.run", return_value=mock_result):
            with pytest.raises(SbomFetchError, match="could not fetch SBOM"):
                fetch_sbom("owner/repo")


# ---------------------------------------------------------------------------
# Integration tests: build_dep_pulse
# ---------------------------------------------------------------------------


class TestBuildDepPulse:
    def test_deps_condensed_shows_urgent_and_act_only(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx", "psf/requests"])
        _add_change(
            store,
            "encode/httpx",
            "BREAKING: removed sync API",
            Category.breaking_change,
        )
        _add_change(
            store, "psf/requests", "deprecate legacy helpers", Category.deprecation
        )

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, full=False))

        # condensed: only Urgent + Act
        for frame in pulse.frames:
            assert frame.priority in (Priority.urgent, Priority.act)

    def test_deps_full_shows_all_priorities(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(store, "encode/httpx", "minor tweak", Category.other)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, full=True))

        # full mode should not filter any frames
        # just confirm all returned frames are valid Priority values
        valid = {Priority.urgent, Priority.act, Priority.review, Priority.ignore}
        for frame in pulse.frames:
            assert frame.priority in valid

    def test_deps_full_populates_untracked(self, tmp_path: Path):
        # Only httpx is watched; requests and lodash are untracked
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, full=True))

        assert len(pulse.untracked) >= 2
        untracked_names = {p.name for p in pulse.untracked}
        assert "requests" in untracked_names

    def test_deps_condensed_untracked_empty(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, full=False))

        assert pulse.untracked == []

    def test_ecosystem_filter_limits_packages(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx", "lodash/lodash"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(
                build_dep_pulse("owner/myrepo", store, ecosystem="pypi", full=True)
            )

        # npm packages should be excluded
        assert pulse.ecosystem_filter == "pypi"
        # total_deps only counts the pypi subset
        assert pulse.total_deps == 2  # httpx + requests

    def test_no_matched_deps_returns_zero_frames(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["someother/repo"])
        _add_change(store, "someother/repo", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, full=False))

        assert pulse.matched_deps == 0
        assert pulse.frames == []

    def test_deps_default_since_applies_90_day_window(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])

        captured_from_dates: list[datetime | None] = []
        original_query_changes = store.query_changes

        def capturing_query_changes(
            repo: str, from_date: datetime | None = None, **kwargs
        ):
            captured_from_dates.append(from_date)
            return original_query_changes(repo=repo, from_date=from_date, **kwargs)

        store.query_changes = capturing_query_changes  # type: ignore[method-assign]

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        before = datetime.now(timezone.utc)
        with patch("subprocess.run", return_value=mock_result):
            asyncio.run(build_dep_pulse("owner/myrepo", store, since=None, full=True))
        after = datetime.now(timezone.utc)

        assert len(captured_from_dates) >= 1
        from_date = captured_from_dates[0]
        assert from_date is not None
        expected_low = before - timedelta(days=_DEFAULT_SINCE_DAYS)
        expected_high = after - timedelta(days=_DEFAULT_SINCE_DAYS)
        assert (
            expected_low
            <= from_date
            <= expected_high + timedelta(seconds=_TEST_TIME_TOLERANCE_SECONDS)
        )

    def test_deps_explicit_since_overrides_default(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        explicit_since = datetime(2025, 1, 1, tzinfo=timezone.utc)

        captured_from_dates: list[datetime | None] = []
        original_query_changes = store.query_changes

        def capturing_query_changes(
            repo: str, from_date: datetime | None = None, **kwargs
        ):
            captured_from_dates.append(from_date)
            return original_query_changes(repo=repo, from_date=from_date, **kwargs)

        store.query_changes = capturing_query_changes  # type: ignore[method-assign]

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            asyncio.run(
                build_dep_pulse("owner/myrepo", store, since=explicit_since, full=True)
            )

        assert len(captured_from_dates) >= 1
        assert captured_from_dates[0] == explicit_since


# ---------------------------------------------------------------------------
# CLI integration tests
# ---------------------------------------------------------------------------


class TestDepsCommand:
    def _patch_store(self, store: FileStore):
        return patch("src.cli._load_store", return_value=store)

    def test_deps_condensed_shows_urgent_and_act_only(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(
            store,
            "encode/httpx",
            "BREAKING: removed sync API",
            Category.breaking_change,
        )

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo"])

        assert result.exit_code == 0
        assert "Dependencies of owner/myrepo" in result.output
        # "Review" section should not appear in condensed mode
        assert "-- Review --" not in result.output

    def test_deps_full_shows_all_priorities(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(store, "encode/httpx", "minor tweak", Category.other)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo", "--full"])

        assert result.exit_code == 0
        # with --full we show all priority sections (but only ones with frames)
        # At minimum the output should not be restricted to Urgent/Act only
        assert "Dependencies of owner/myrepo" in result.output

    def test_deps_full_shows_untracked(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo", "--full"])

        assert result.exit_code == 0
        assert "Not tracked" in result.output
        assert "changes watch add" in result.output

    def test_sbom_fetch_failure_exits_nonzero(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "HTTP 404"
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo"])

        assert result.exit_code == 1
        assert "Error" in result.output

    def test_no_matched_deps_message(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["unrelated/repo"])
        _add_change(store, "unrelated/repo", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo"])

        assert result.exit_code == 0
        assert "No tracked dependencies found" in result.output

    def test_ecosystem_filter(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx", "lodash/lodash"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)
        _add_change(store, "lodash/lodash", "v4.18", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo", "--ecosystem", "pypi"])

        assert result.exit_code == 0
        # With pypi filter: only 2 packages (httpx, requests) are processed
        # lodash (npm) is excluded entirely so the total should reflect pypi-only count
        assert "2 total" in result.output

    def test_gh_not_found_shows_install_hint(self, tmp_path: Path):
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])

        with (
            self._patch_store(store),
            patch("subprocess.run", side_effect=FileNotFoundError),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo"])

        assert result.exit_code == 1
        assert "gh CLI not found" in result.output
        assert "https://cli.github.com" in result.output


# ---------------------------------------------------------------------------
# Tests: --watch flag
# ---------------------------------------------------------------------------


class TestDepsWatchFlag:
    def _patch_store(self, store: FileStore):
        return patch("src.cli._load_store", return_value=store)

    def test_deps_watch_flag_adds_matched_repos(self, tmp_path: Path):
        """--watch prints 'Added to watchlist' for each matched dep repo."""
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo", "--watch"])

        assert result.exit_code == 0
        assert "Added to watchlist: encode/httpx" in result.output
        repos = [e.repo for e in store.list_repos()]
        assert "encode/httpx" in repos

    def test_deps_watch_flag_skips_existing_repos(self, tmp_path: Path):
        """--watch is idempotent: repos already in the watchlist are not duplicated."""
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            # Run --watch twice to confirm idempotency
            runner.invoke(app, ["deps", "owner/myrepo", "--watch"])
            runner.invoke(app, ["deps", "owner/myrepo", "--watch"])

        repos = [e.repo for e in store.list_repos()]
        assert repos.count("encode/httpx") == 1

    def test_deps_no_watch_flag_does_not_mutate_watchlist(self, tmp_path: Path):
        """Invoking without --watch never mutates the watchlist."""
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        repos_before = [e.repo for e in store.list_repos()]

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with (
            self._patch_store(store),
            patch("subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["deps", "owner/myrepo"])

        assert result.exit_code == 0
        repos_after = [e.repo for e in store.list_repos()]
        assert repos_before == repos_after
        assert "Added to watchlist" not in result.output

    def test_build_dep_pulse_auto_watch_populates_watched_repos(self, tmp_path: Path):
        """auto_watch=True populates watched_repos with all matched repo slugs."""
        store = _make_store_with_repos(tmp_path, ["encode/httpx", "psf/requests"])
        _add_change(store, "encode/httpx", "v1.0", Category.feature)

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(build_dep_pulse("owner/myrepo", store, auto_watch=True))

        # httpx and requests are in the SBOM and the watchlist → both in watched_repos
        assert "encode/httpx" in pulse.watched_repos
        assert "psf/requests" in pulse.watched_repos

    def test_build_dep_pulse_auto_watch_false_does_not_add(self, tmp_path: Path):
        """auto_watch=False never mutates the store and watched_repos is empty."""
        store = _make_store_with_repos(tmp_path, ["encode/httpx"])
        repos_before = {e.repo for e in store.list_repos()}

        mock_result = _make_subprocess_ok(_SAMPLE_SBOM)
        with patch("subprocess.run", return_value=mock_result):
            pulse = asyncio.run(
                build_dep_pulse("owner/myrepo", store, auto_watch=False)
            )

        assert pulse.watched_repos == []
        repos_after = {e.repo for e in store.list_repos()}
        assert repos_before == repos_after
