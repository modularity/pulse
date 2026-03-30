# Copilot Instructions

Stack:
- Python 3.11+
- Typer (CLI)
- Pydantic v2
- pytest
- httpx (async)
- ruff

Entry points:
- Main CLI app: src/cli.py
- Pydantic models: src/models.py
- File-backed store: src/store.py
- GitHub API integration: src/github_client.py

Persistence:
- Store is file-backed JSON at `~/.local/share/pulse/store.json` (via `FileStore` in src/store.py)

Key files:
- src/cli.py — Typer CLI commands (entry point)
- src/store.py — FileStore: persists watchlist and change feed to JSON
- src/enrich.py — enriches change entries with metadata
- src/priority.py — priority scoring logic
- src/render.py — Rich-based output rendering
- src/category.py — label-to-category mapping logic
- src/github_client.py — GitHub API integration
- src/sync.py — syncs a repo's releases/tags from GitHub
- src/data/default_watchlist.json — repos loaded into the store at startup

Conventions:
- All timestamps must be timezone-aware UTC datetimes
- The store is file-backed; do not switch to an in-memory store or add a database without explicit instruction
- New CLI commands belong in src/cli.py as Typer commands or sub-commands
- **Read before modify:** Before changing any existing function in `src/`, read the full containing module. Understand the current signature, return type, and callers before making any edits. The issue body describes *intent* — the source file is ground truth. If the issue description conflicts with the source, stop and post a clarifying comment on the issue rather than implementing against the wrong model.

Testing:
- Tests go in tests/. Mirror the source module name: src/store.py → tests/test_store.py
- Use fixtures from tests/conftest.py
- Use respx for HTTP mocking
- Never hit real GitHub API in tests

Commands:
- Run tests: pytest --tb=short
- Run linting: ruff check src/ tests/
- Check formatting: ruff format --check src/ tests/   # also a CI gate
- Run coverage: pytest --cov=src --cov-report=term-missing

## Shell conventions (Windows / PowerShell)

When running `gh` CLI commands that accept multi-line Markdown bodies (issues, PRs, comments):

1. **Always use `--body-file <tmpfile>`** — never inline `--body "..."`. PowerShell backtick escaping in double-quoted strings corrupts Markdown backtick spans and path segments.
2. **Always use `@'...'@` (single-quote here-string)** when building the temp file content. Single-quote here-strings are fully literal — no escape sequences, no variable expansion, no backtick interpretation. `@"..."@` (double-quote here-string) still interprets backtick sequences even when the result is written to a file, corrupting content before `gh` reads it (e.g., `` `t `` → tab corrupts `tests/` → `<tab>ests/`).

Canonical pattern:

```powershell
$tmp = ".tmp_body.md"
@'
## Section

Content with `backticks` and paths like tests/ and restrict-to-tests.sh
'@ | Set-Content -Path $tmp -Encoding utf8

gh issue create --title "..." --label "..." --body-file $tmp
Remove-Item $tmp
```
