"""Tests for src/resources.py and related CLI command."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.models import (
    Category,
    ChangeEntry,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.resources import (
    discover_resources,
    scan_description,
    search_repo_for_resources,
)

runner = CliRunner()


def _make_entry(**kwargs) -> ChangeEntry:
    defaults = dict(
        repo="owner/repo",
        source_type=SourceType.release,
        title="v1.0.0",
        description=None,
        category=Category.breaking_change,
        author="alice",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        url="https://github.com/owner/repo/releases/tag/v1.0.0",
    )
    defaults.update(kwargs)
    return ChangeEntry(**defaults)


class TestScanDescription:
    def test_scan_finds_migration_heading(self):
        description = "## Migration Guide\nFollow these steps to migrate."
        results = scan_description(description, Category.breaking_change, "owner/repo")
        assert any("Migration" in r.label for r in results)

    def test_scan_finds_doc_urls(self):
        description = "See https://docs.example.com/guide for details"
        results = scan_description(description, Category.feature, "owner/repo")
        assert any(r.url == "https://docs.example.com/guide" for r in results)

    def test_scan_finds_github_blob_md_urls(self):
        description = (
            "Upgrade notes: https://github.com/owner/repo/blob/main/docs/UPGRADE.md"
        )
        results = scan_description(description, Category.other, "owner/repo")
        assert any("UPGRADE.md" in r.url for r in results)

    def test_scan_empty_description_returns_empty(self):
        results = scan_description(None, Category.breaking_change, "owner/repo")
        assert results == []

    def test_scan_limits_to_200_lines(self):
        # Migration heading on line 250 — beyond the scan limit
        lines = ["line content"] * 249 + ["## Migration Guide\nSteps here"]
        description = "\n".join(lines)
        results = scan_description(description, Category.breaking_change, "owner/repo")
        assert not any("Migration" in r.label for r in results)

    def test_scan_feature_heading_detected(self):
        description = "## Getting Started\nInstall the package with pip."
        results = scan_description(description, Category.feature, "owner/repo")
        assert any("Documentation" in r.label for r in results)

    def test_scan_deduplicates_urls(self):
        url = "https://docs.example.com/api"
        description = f"See {url} and also {url}"
        results = scan_description(description, Category.feature, "owner/repo")
        urls = [r.url for r in results if r.url == url]
        assert len(urls) == 1


class TestSearchRepoForResources:
    def test_search_fallback_breaking_change(self):
        mock_result = MagicMock()
        mock_result.stdout = "owner/repo:docs/MIGRATION.md: migrate from v1\n"
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            search_repo_for_resources(
                "owner/repo", Category.breaking_change, "Breaking release"
            )
        call_args = mock_run.call_args[0][0]
        assert "migration" in call_args

    def test_search_fallback_feature_extracts_keyword(self):
        mock_result = MagicMock()
        mock_result.stdout = "owner/repo:docs/websocket.md: WebSocket setup\n"
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            search_repo_for_resources(
                "owner/repo", Category.feature, "feat: add WebSocket support"
            )
        call_args = mock_run.call_args[0][0]
        # keyword should be extracted from title (not "migration")
        assert "migration" not in call_args

    def test_search_timeout_returns_empty(self):
        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="gh", timeout=5)
        ):
            results = search_repo_for_resources(
                "owner/repo", Category.breaking_change, "v2.0"
            )
        assert results == []

    def test_search_parses_output_into_resources(self):
        mock_result = MagicMock()
        mock_result.stdout = "owner/repo:docs/MIGRATION.md: some matched line\n"
        with patch("subprocess.run", return_value=mock_result):
            results = search_repo_for_resources(
                "owner/repo", Category.breaking_change, "v2.0"
            )
        assert len(results) == 1
        assert "docs/MIGRATION.md" in results[0].url


class TestDiscoverResources:
    @pytest.mark.asyncio
    async def test_discover_skips_search_when_scan_has_results(self):
        entry = _make_entry(
            category=Category.breaking_change,
            description="## Migration Guide\nSteps to migrate.",
        )
        with patch("src.resources.search_repo_for_resources") as mock_search:
            results = await discover_resources(entry)
        mock_search.assert_not_called()
        assert len(results) > 0

    @pytest.mark.asyncio
    async def test_other_category_skips_search_fallback(self):
        entry = _make_entry(category=Category.other, description=None)
        with patch("src.resources.search_repo_for_resources") as mock_search:
            results = await discover_resources(entry)
        mock_search.assert_not_called()
        assert results == []


class TestEnrichResourcesIntegration:
    @pytest.mark.asyncio
    async def test_resources_field_populated_after_enrich(self):
        from src.enrich import enrich

        entry = _make_entry(
            category=Category.feature,
            description="See https://docs.example.com/guide for usage.",
        )
        frame = await enrich(entry)
        assert "https://docs.example.com/guide" in frame.resources


class TestResourcesCLICommand:
    def test_resources_command_prints_results(self, tmp_path):
        from src.store import FileStore

        store = FileStore(tmp_path / "store.json")
        store.add_repo(WatchlistEntry(repo="owner/repo", source=WatchlistSource.manual))
        entry = _make_entry(
            repo="owner/repo",
            category=Category.feature,
            description="See https://docs.example.com/guide for details",
        )
        store.add_changes([entry])

        with patch("src.cli._load_store", return_value=store):
            result = runner.invoke(app, ["resources", entry.id])

        assert result.exit_code == 0
        assert "https://docs.example.com/guide" in result.output

    def test_resources_command_not_found(self, tmp_path):
        from src.store import FileStore

        store = FileStore(tmp_path / "store.json")

        with patch("src.cli._load_store", return_value=store):
            result = runner.invoke(app, ["resources", "nonexistent-id"])

        assert result.exit_code == 1
        assert "no entry with ID" in result.output

    def test_resources_command_prints_no_resources_message(self, tmp_path):
        from src.store import FileStore

        store = FileStore(tmp_path / "store.json")
        store.add_repo(WatchlistEntry(repo="owner/repo", source=WatchlistSource.manual))
        entry = _make_entry(
            repo="owner/repo", category=Category.other, description=None
        )
        store.add_changes([entry])

        mock_proc = MagicMock()
        mock_proc.stdout = ""
        with (
            patch("src.cli._load_store", return_value=store),
            patch("subprocess.run", return_value=mock_proc),
        ):
            result = runner.invoke(app, ["resources", entry.id])

        assert result.exit_code == 0
        assert "No resources found" in result.output
