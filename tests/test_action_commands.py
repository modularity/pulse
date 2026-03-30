"""Tests for action commands: open, issue, check, security."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from typer.testing import CliRunner

from src.cli import app
from src.models import (
    Category,
    ChangeEntry,
    SourceType,
    WatchlistEntry,
    WatchlistSource,
)
from src.store import FeedStore

runner = CliRunner()

_REPO = "owner/some-package"
_ENTRY_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_ENTRY_URL = "https://github.com/owner/some-package/releases/tag/v1.0.0"


def _make_store() -> FeedStore:
    store = FeedStore()
    store.add_repo(WatchlistEntry(repo=_REPO, source=WatchlistSource.manual))
    store.add_changes(
        [
            ChangeEntry(
                id=_ENTRY_ID,
                repo=_REPO,
                source_type=SourceType.release,
                title="v1.0.0 Release",
                description="Some release description.",
                category=Category.feature,
                author="alice",
                timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
                url=_ENTRY_URL,
            )
        ]
    )
    return store


def _patch_store(store: FeedStore):
    return patch("src.cli._load_store", return_value=store)


class TestChangesOpen:
    def test_open_calls_typer_launch(self):
        store = _make_store()
        with _patch_store(store), patch("typer.launch") as mock_launch:
            result = runner.invoke(app, ["open", _ENTRY_ID])

        assert result.exit_code == 0
        mock_launch.assert_called_once_with(_ENTRY_URL)

    def test_open_not_found_exits_nonzero(self):
        store = _make_store()
        with _patch_store(store), patch("typer.launch") as mock_launch:
            result = runner.invoke(app, ["open", "nonexistent-id"])

        assert result.exit_code != 0
        assert "Error" in result.output
        mock_launch.assert_not_called()


class TestChangesIssue:
    def test_issue_confirmed_creates_issue(self):
        store = _make_store()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "https://github.com/owner/some-package/issues/1\n"
        mock_result.stderr = ""

        with (
            _patch_store(store),
            patch("subprocess.run", return_value=mock_result) as mock_run,
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("Mocked TL;DR", None)),
            ),
        ):
            result = runner.invoke(app, ["issue", _ENTRY_ID], input="y\n")

        assert result.exit_code == 0
        mock_run.assert_called_once()
        call_args = mock_run.call_args[0][0]
        assert "gh" in call_args
        assert "issue" in call_args
        assert "create" in call_args
        assert "--repo" in call_args
        assert _REPO in call_args
        assert "https://github.com/owner/some-package/issues/1" in result.output

    def test_issue_aborted_skips_creation(self):
        store = _make_store()

        with (
            _patch_store(store),
            patch("subprocess.run") as mock_run,
            patch(
                "src.summarize.extract_tldr",
                new=AsyncMock(return_value=("Mocked TL;DR", None)),
            ),
        ):
            result = runner.invoke(app, ["issue", _ENTRY_ID], input="n\n")

        assert result.exit_code == 0
        assert "Aborted" in result.output
        mock_run.assert_not_called()

    def test_issue_not_found_exits_nonzero(self):
        store = _make_store()

        with _patch_store(store):
            result = runner.invoke(app, ["issue", "nonexistent-id"])

        assert result.exit_code != 0
        assert "Error" in result.output


class TestChangesCheck:
    def test_check_finds_imports(self, tmp_path: Path):
        py_file = tmp_path / "app.py"
        py_file.write_text("import some_package\nfrom some_package import thing\n")

        store = _make_store()
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            with _patch_store(store):
                result = runner.invoke(app, ["check", _ENTRY_ID])
        finally:
            os.chdir(old_cwd)

        assert result.exit_code == 0
        assert "some_package" in result.output
        assert "app.py" in result.output

    def test_check_no_imports_found(self, tmp_path: Path):
        (tmp_path / "app.py").write_text("print('hello')\n")

        store = _make_store()
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            with _patch_store(store):
                result = runner.invoke(app, ["check", _ENTRY_ID])
        finally:
            os.chdir(old_cwd)

        assert result.exit_code == 0
        assert "No imports of some_package found in this project." in result.output

    def test_check_no_false_positive_on_longer_name(self, tmp_path: Path):
        (tmp_path / "app.py").write_text(
            "import some_package_extra\nfrom some_package_extra import x\n"
        )

        store = _make_store()
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            with _patch_store(store):
                result = runner.invoke(app, ["check", _ENTRY_ID])
        finally:
            os.chdir(old_cwd)

        assert result.exit_code == 0
        assert "No imports of some_package found in this project." in result.output

    def test_check_not_found_exits_nonzero(self):
        store = _make_store()

        with _patch_store(store):
            result = runner.invoke(app, ["check", "nonexistent-id"])

        assert result.exit_code != 0
        assert "Error" in result.output


class TestChangesSecurity:
    def test_security_no_advisories(self):
        store = _make_store()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps([])
        mock_result.stderr = ""

        with _patch_store(store), patch("subprocess.run", return_value=mock_result):
            result = runner.invoke(app, ["security", _ENTRY_ID])

        assert result.exit_code == 0
        assert "No known advisories for some_package." in result.output

    def test_security_advisory_found(self):
        store = _make_store()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps(
            [
                {
                    "ghsa_id": "GHSA-1234-5678-9abc",
                    "severity": "high",
                    "summary": "Remote code execution via crafted input",
                }
            ]
        )
        mock_result.stderr = ""

        with _patch_store(store), patch("subprocess.run", return_value=mock_result):
            result = runner.invoke(app, ["security", _ENTRY_ID])

        assert result.exit_code == 0
        assert "GHSA-1234-5678-9abc" in result.output
        assert "high" in result.output
        assert "Remote code execution" in result.output

    def test_security_gh_not_available(self):
        store = _make_store()

        with (
            _patch_store(store),
            patch("subprocess.run", side_effect=FileNotFoundError),
        ):
            result = runner.invoke(app, ["security", _ENTRY_ID])

        assert result.exit_code != 0
        assert "Error" in result.output
        assert "gh" in result.output.lower()

    def test_security_not_found_exits_nonzero(self):
        store = _make_store()

        with _patch_store(store):
            result = runner.invoke(app, ["security", "nonexistent-id"])

        assert result.exit_code != 0
        assert "Error" in result.output
