---
description: "Use when writing, reviewing, or generating pytest tests for the change feed service. Covers naming conventions, fixture usage, mocking patterns, and assertion quality."
applyTo: "tests/**/*.py"
---

# Pytest Testing Conventions for Change Feed Service

## General Guidelines
- **Always use fixtures from `tests/conftest.py`** rather than creating inline setup code in test files.
- **Test naming:** Use the pattern `test_<action>_<condition>_<expected_result>` (e.g., `test_sync_missing_repo_returns_404`).
- **Assertions:** Every test must have at least one assertion beyond HTTP status code — always verify response body content or returned data.
- **Mocking:** Use `respx` to mock all GitHub API calls. **Never** make real HTTP requests in tests.
- **Single responsibility:** Each test function should test exactly one behavior. Avoid multi-step scenario tests in a single function.
- **Grouping:** Group related tests in a class named `Test<FeatureName>` (e.g., `TestWatchlistRoutes`).

## Fixtures

### `file_store` — canonical fixture for CLI tests

CLI tests that need a `FileStore` (i.e., tests that patch `_load_store()`) **must** use the `file_store` fixture from `tests/conftest.py`. It returns a `FileStore` backed by a temporary file and is the canonical replacement for the old `_make_store(tmp_path)` helper pattern.

```python
def test_watch_list_empty_shows_no_repos(self, file_store):
    with _patch_store(file_store):
        result = runner.invoke(app, ["watch", "list"])
    assert result.exit_code == 0
    assert "No repos" in result.output
```

If a test also needs `tmp_path` for other file operations (e.g., writing a fixture file or loading `AppConfig`), request both fixtures — pytest injects the same `tmp_path` to both, so `file_store` is backed by `tmp_path / "store.json"`:

```python
def test_something(self, tmp_path, file_store):
    config = AppConfig(store_path=tmp_path / "store.json")
    ...
```

### Module-level `_patch_store` helper

`_patch_store(store)` is an acceptable module-level context-manager helper. It wraps `unittest.mock.patch`, which cannot be expressed as a pytest fixture without yielding, and the current pattern is clear and correct.

### `store` and `seeded_store` — non-CLI tests

`store` and `seeded_store` return an in-memory `FeedStore` and are intended for unit tests that do **not** go through the CLI entry point. Do not replace them with `file_store`.

## Example: Well-Formed Test for `watch list`

```python
from typer.testing import CliRunner
from src.cli import app

class TestWatchCommands:
    def test_watch_list_empty_shows_no_repos(self, file_store):
        with _patch_store(file_store):
            result = runner.invoke(app, ["watch", "list"])
        assert result.exit_code == 0
        assert "No repos" in result.output
```
