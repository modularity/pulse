from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx
import typer
from rich.table import Table
from rich.console import Console

from src.config import DEFAULT_CONFIG_PATH, DEFAULT_STORE_PATH, load_config, save_config
from src.deps import SbomFetchError, build_dep_pulse
from src.enrich import enrich_all
from src.github_client import (
    AuthError,
    RateLimitError,
    TimeoutError,
    check_repo,
    fetch_rate_limit,
)
from src.models import Category, Priority, WatchlistEntry, WatchlistSource
from src.priority import assign_priority
from src.render import PulseMeta, PulseOptions, render_error, render_pulse
from src.resources import discover_resources
from src.store import FileStore
from src.sync import sync_repo

app = typer.Typer(name="changes", help="GitHub change feed CLI")
watch_app = typer.Typer()
app.add_typer(watch_app, name="watch")

console = Console()

_CATEGORY_WEIGHT: dict[str, int] = {
    "breaking_change": 0,
    "bugfix": 1,
    "deprecation": 2,
    "feature": 3,
    "other": 4,
}


def _sym(unicode_char: str, ascii_fallback: str) -> str:
    """Return unicode_char if the console can encode it, else ascii_fallback."""
    try:
        unicode_char.encode(console.encoding or "utf-8")
        return unicode_char
    except (UnicodeEncodeError, LookupError):
        return ascii_fallback


_DEFAULT_WATCHLIST = Path(__file__).parent / "data" / "default_watchlist.json"


def _resolve_github_token() -> str | None:
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except FileNotFoundError:
        pass  # gh not installed — fall through
    typer.echo(
        "[warn] No GitHub token found — API requests are rate-limited to 60/hr."
        " To authenticate, set the GITHUB_TOKEN environment variable"
        " or run: gh auth login"
    )
    return None


def _load_store() -> FileStore:
    config = load_config()
    return FileStore(config.store_path)


def _load_default_watchlist_if_empty(store: FileStore) -> None:
    if store.list_repos():
        return
    if not _DEFAULT_WATCHLIST.exists():
        return
    with _DEFAULT_WATCHLIST.open() as f:
        entries = json.load(f)
    for item in entries:
        store.add_repo(
            WatchlistEntry(
                repo=item["repo"],
                alias=item.get("alias"),
                source=WatchlistSource.curated,
            )
        )


def _format_relative_time(dt: datetime | None) -> str:
    """Return a short human-readable string describing how long ago *dt* was.

    Thresholds (applied in order):
      - ``None``    → ``"never"``
      - < 60 s      → ``"Ns ago"``
      - < 60 min    → ``"Nm ago"``
      - < 24 h      → ``"Nh ago"``
      - otherwise   → ``"Nd ago"``

    Future timestamps (dt > now) are treated as "just now".
    """
    if dt is None:
        return "never"
    now = datetime.now(timezone.utc)
    total_seconds = max(0, int((now - dt).total_seconds()))
    if total_seconds < 60:
        return "just now" if total_seconds == 0 else f"{total_seconds}s ago"
    minutes = total_seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


@app.callback()
def callback() -> None:
    """GitHub change feed CLI — run any command with --help for usage details."""
    if not DEFAULT_CONFIG_PATH.exists():
        if (
            not DEFAULT_STORE_PATH.exists()
            or not FileStore(DEFAULT_STORE_PATH).list_repos()
        ):
            typer.echo(
                "[hint] No config file found at"
                f" {DEFAULT_CONFIG_PATH}."
                " Run: changes setup"
            )


@app.command()
def sync(
    repo: Optional[str] = typer.Option(None, "--repo", help="OWNER/REPO to sync"),
    since: Optional[str] = typer.Option(None, "--since", help="ISO date string"),
) -> None:
    """Sync GitHub releases and PRs into the local store."""
    token = _resolve_github_token()
    if token:
        os.environ["GITHUB_TOKEN"] = token

    store = _load_store()
    _load_default_watchlist_if_empty(store)

    since_dt: datetime | None = None
    if since is not None:
        since_dt = datetime.fromisoformat(since)
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=timezone.utc)

    if repo is not None:
        entry = store.get_repo(repo)
        if entry is None:
            typer.echo(f"Error: {repo!r} is not in the watchlist")
            raise typer.Exit(1)
        effective_since = since_dt if since_dt is not None else entry.last_synced_at
        try:
            count = asyncio.run(sync_repo(repo, effective_since, store))
        except (RateLimitError, AuthError) as e:
            typer.echo(f"Error: {e}", err=True)
            raise typer.Exit(1)
        except (TimeoutError, httpx.TimeoutException):
            typer.echo(
                f"Error: request timed out syncing {repo}. "
                "Try narrowing the window with --since (e.g. --since 2026-01-01).",
                err=True,
            )
            raise typer.Exit(1)
        console.print(f"[green]{_sym('✓', 'OK')}[/green] {repo}  (+{count} entries)")
        if count == 0 and effective_since is None:
            console.print(
                f"[yellow]{_sym('⚠', '!')}[/yellow] {repo}  (0 entries — repo may be too large or empty)"
            )
        typer.echo(f"Synced {count} new entries across 1 repo")
        return

    repos = store.list_repos()
    total = 0
    errors: list[str] = []

    async def _sync_all() -> None:
        nonlocal total
        sem = asyncio.Semaphore(5)

        async def _sync_one(entry: WatchlistEntry) -> None:
            nonlocal total
            effective_since = since_dt if since_dt is not None else entry.last_synced_at
            async with sem:
                last_exc: BaseException | None = None
                for attempt in range(3):
                    if attempt > 0:
                        await asyncio.sleep(2**attempt)
                    try:
                        count = await sync_repo(entry.repo, effective_since, store)
                        total += count
                        console.print(
                            f"[green]{_sym('✓', 'OK')}[/green] {entry.repo}  (+{count} entries)"
                        )
                        if count == 0 and effective_since is None:
                            console.print(
                                f"[yellow]{_sym('⚠', '!')}[/yellow] {entry.repo}  (0 entries — repo may be too large or empty)"
                            )
                        return
                    except (RateLimitError, AuthError):
                        raise
                    except (TimeoutError, httpx.TimeoutException) as exc:
                        last_exc = exc
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code >= 500:
                            last_exc = exc
                        else:
                            errors.append(entry.repo)
                            store.update_sync_error(
                                entry.repo, str(exc), datetime.now(timezone.utc)
                            )
                            console.print(
                                f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({exc})"
                            )
                            return
                    except Exception as exc:
                        errors.append(entry.repo)
                        store.update_sync_error(
                            entry.repo, str(exc), datetime.now(timezone.utc)
                        )
                        console.print(
                            f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({exc})"
                        )
                        return
                if last_exc is None:
                    return  # all attempts succeeded — already returned above
                errors.append(entry.repo)
                store.update_sync_error(
                    entry.repo, str(last_exc), datetime.now(timezone.utc)
                )
                if isinstance(last_exc, (TimeoutError, httpx.TimeoutException)):
                    typer.echo(
                        f"Warning: request timed out syncing {entry.repo}. "
                        "Try narrowing the window with --since (e.g. --since 2026-01-01).",
                        err=True,
                    )
                else:
                    console.print(
                        f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({last_exc})"
                    )

        await asyncio.gather(*[_sync_one(e) for e in repos])

    try:
        asyncio.run(_sync_all())
    except (RateLimitError, AuthError) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Synced {total} new entries across {len(repos)} repos")


@watch_app.command("add")
def watch_add(
    repo: str = typer.Argument(..., help="OWNER/REPO to add"),
    alias: Optional[str] = typer.Option(None, "--alias", help="Human-readable label"),
) -> None:
    """Add a repository to the watchlist."""
    if not re.match(r"^[^/]+/[^/]+$", repo):
        typer.echo(f"Error: {repo!r} is not in OWNER/REPO format")
        raise typer.Exit(1)
    store = _load_store()
    store.add_repo(
        WatchlistEntry(repo=repo, alias=alias, source=WatchlistSource.manual)
    )
    typer.echo(f"Added {repo} to watchlist")


@watch_app.command("rm")
def watch_rm(
    repo: str = typer.Argument(..., help="OWNER/REPO to remove"),
) -> None:
    """Remove a repository from the watchlist."""
    store = _load_store()
    removed = store.remove_repo(repo)
    if removed:
        typer.echo(f"Removed {repo}")
    else:
        typer.echo(f"Not found: {repo}")
        raise typer.Exit(1)


@watch_app.command("list")
def watch_list() -> None:
    """List all watched repositories."""
    store = _load_store()
    repos = store.list_repos()

    table = Table(show_header=True, header_style="bold")
    table.add_column("REPO", no_wrap=True, min_width=30)
    table.add_column("ALIAS")
    table.add_column("LAST SYNCED")
    table.add_column("ENTRIES")

    for entry in repos:
        count = len(store.query_changes(repo=entry.repo))
        if entry.last_sync_error is not None and count == 0:
            short_err = entry.last_sync_error[:60]
            entries_cell = f"[red]0 (sync failed: {short_err})[/red]"
        elif count == 0 and entry.last_synced_at is not None:
            entries_cell = "[dim]0 (no releases)[/dim]"
        else:
            entries_cell = str(count)
        table.add_row(
            entry.repo,
            entry.alias or "",
            _format_relative_time(entry.last_synced_at),
            entries_cell,
        )

    console.print(table)


@watch_app.command("validate")
def watch_validate() -> None:
    """Check each watchlist repo for 200/301/404 without modifying the watchlist."""
    store = _load_store()
    repos = store.list_repos()

    ok_count = 0
    redirected_count = 0
    not_found_count = 0
    other_count = 0
    sync_warn_count = 0

    async def _check_all() -> None:
        nonlocal \
            ok_count, \
            redirected_count, \
            not_found_count, \
            other_count, \
            sync_warn_count
        for entry in repos:
            status, redirect_target = await check_repo(entry.repo)
            if status == 200:
                ok_count += 1
                console.print(f"[green]{_sym('✓', 'OK')}[/green] {entry.repo}")
                if entry.last_sync_error is not None:
                    sync_warn_count += 1
                    short_err = entry.last_sync_error[:60]
                    console.print(
                        f"  [dim]\\[warn] last sync failed: {short_err}[/dim]"
                    )
            elif status == 301:
                redirected_count += 1
                target = redirect_target or "unknown"
                console.print(
                    f"[yellow]{_sym('⟳', '->')}[/yellow] {entry.repo} → {target} (redirected)"
                )
            elif status == 404:
                not_found_count += 1
                console.print(
                    f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo} (not found)"
                )
            else:
                other_count += 1
                console.print(f"[dim]?[/dim] {entry.repo} ({status})")

    asyncio.run(_check_all())

    ok_part = f"{ok_count} OK"
    if sync_warn_count:
        ok_part += f" ({sync_warn_count} with sync warnings)"
    parts = [
        ok_part,
        f"{redirected_count} redirected",
        f"{not_found_count} not found",
    ]
    if other_count:
        parts.append(f"{other_count} other")
    typer.echo(", ".join(parts))


@app.command()
def status() -> None:
    """Show overall status: entry count, watchlist size, config."""
    store = _load_store()
    config = load_config()
    repos = store.list_repos()
    total_entries = len(store.query_changes())

    typer.echo(f"Total entries:  {total_entries}")
    typer.echo(f"Watchlist size: {len(repos)}")
    typer.echo(f"Model:          {config.model or '(not configured)'}")
    typer.echo(f"Store path:     {config.store_path}")

    token = _resolve_github_token()
    rate = asyncio.run(fetch_rate_limit(token=token))
    if rate:
        remaining = rate.get("remaining")
        limit = rate.get("limit")
        reset_ts = rate.get("reset")
        if remaining is not None and limit is not None and reset_ts is not None:
            now = datetime.now(timezone.utc)
            delta_seconds = max(0, int(reset_ts - now.timestamp()))
            delta_minutes = delta_seconds // 60
            if delta_minutes < 60:
                reset_str = f"{delta_minutes} min"
            else:
                reset_str = f"{delta_minutes // 60} hr"
            if limit == 60 and token is not None:
                auth_note = "  (unauthenticated — token not applied)"
            elif limit == 60 and token is None:
                auth_note = "  (unauthenticated)"
            else:
                auth_note = ""
            typer.echo(
                f"GitHub API:     {remaining} / {limit} requests remaining"
                f"  (resets in {reset_str}){auth_note}"
            )

    if repos:
        typer.echo("")
        watch_list()

    error_repos = [r for r in repos if r.last_sync_error is not None]
    if error_repos:
        typer.echo(
            f"\n{len(error_repos)} repo(s) failed last sync — run 'changes sync' to retry"
        )


@app.command()
def setup(
    no_sync: bool = typer.Option(False, "--no-sync", help="Skip initial sync step"),
) -> None:
    """First-run wizard: configure GitHub token, LLM model, and run initial sync."""
    # Step 1 — Token detection
    token: str | None = os.environ.get("GITHUB_TOKEN") or None
    if token:
        typer.echo("Found GitHub token in environment.")
    else:
        try:
            result = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                token = result.stdout.strip() or None
                if token:
                    typer.echo("Found token via gh CLI.")
        except FileNotFoundError:
            pass  # gh not installed — fall through to manual prompt
        if not token:
            token = (
                typer.prompt("GitHub token (leave blank to skip)", default="") or None
            )
            if not token:
                typer.echo(
                    "[warn] No GitHub token — API requests are rate-limited to 60/hr."
                )

    # Step 2 — LLM model selection
    config = load_config()
    if token:
        config.github_token = token
        os.environ["GITHUB_TOKEN"] = token

    options: list[str] = []
    try:
        with httpx.Client(timeout=2.0) as client:
            resp = client.get("http://localhost:11434/api/tags")
            resp.raise_for_status()
            data = resp.json()
            for model_info in data.get("models", []):
                name = model_info.get("name", "")
                if name:
                    options.append(f"ollama/{name}")
    except (httpx.HTTPError, httpx.ConnectError, httpx.TimeoutException, OSError):
        pass  # Ollama not reachable — skip gracefully

    if os.environ.get("OPENAI_API_KEY"):
        options.append("openai/gpt-4o")

    if os.environ.get("ANTHROPIC_API_KEY"):
        options.append("anthropic/claude-3-5-haiku-20241022")

    typer.echo("\nAvailable LLM models:")
    typer.echo("  [0] Skip LLM")
    for i, opt in enumerate(options, 1):
        typer.echo(f"  [{i}] {opt}")

    choice = typer.prompt("Select model number", default="0")
    try:
        idx = int(choice)
    except ValueError:
        idx = 0

    if 1 <= idx <= len(options):
        config.model = options[idx - 1]

    # Write config to disk at end of step 2
    save_config(config)

    # Step 3 — Initial sync (skipped with --no-sync)
    if no_sync:
        return

    store = _load_store()
    _load_default_watchlist_if_empty(store)
    repos = store.list_repos()
    typer.echo(f"Syncing {len(repos)} repos...")

    async def _do_sync() -> None:
        sem = asyncio.Semaphore(5)

        async def _sync_one(entry: WatchlistEntry) -> None:
            async with sem:
                last_exc: BaseException | None = None
                for attempt in range(3):
                    if attempt > 0:
                        await asyncio.sleep(2**attempt)
                    try:
                        await sync_repo(entry.repo, entry.last_synced_at, store)
                        count = len(store.query_changes(repo=entry.repo))
                        console.print(
                            f"[green]{_sym('✓', 'OK')}[/green] {entry.repo}  ({count} entries)"
                        )
                        return
                    except (RateLimitError, AuthError):
                        raise
                    except (TimeoutError, httpx.TimeoutException) as exc:
                        last_exc = exc
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code >= 500:
                            last_exc = exc
                        else:
                            store.update_sync_error(
                                entry.repo, str(exc), datetime.now(timezone.utc)
                            )
                            console.print(
                                f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({exc})"
                            )
                            return
                    except Exception as exc:
                        store.update_sync_error(
                            entry.repo, str(exc), datetime.now(timezone.utc)
                        )
                        console.print(
                            f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({exc})"
                        )
                        return
                if last_exc is None:
                    return  # all attempts succeeded — already returned above
                store.update_sync_error(
                    entry.repo, str(last_exc), datetime.now(timezone.utc)
                )
                console.print(
                    f"[red]{_sym('✗', 'FAIL')}[/red] {entry.repo}  ({last_exc})"
                )

        await asyncio.gather(*[_sync_one(e) for e in repos])

    asyncio.run(_do_sync())
    typer.echo("Done. Run 'changes pulse' to see what changed.")
    zero_entry_repos = [e for e in repos if store.count_for_repo(e.repo) == 0]
    if zero_entry_repos:
        typer.echo(
            f"Tip: {len(zero_entry_repos)} repo(s) returned 0 entries."
            " Run 'changes watch validate' to check for dead or renamed repos."
        )


@app.command()
def pulse(
    repo: Optional[str] = typer.Option(None, "--repo", help="Filter by OWNER/REPO"),
    since: Optional[str] = typer.Option(None, "--since", help="ISO date string"),
    category: Optional[str] = typer.Option(
        None, "--category", help="Filter by category"
    ),
    plain: bool = typer.Option(False, "--plain", help="No ANSI escape codes"),
    limit: int = typer.Option(
        20,
        "--limit",
        "-n",
        help="Max frames per section",
    ),
    json_out: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Display a priority-bucketed change feed."""
    config = load_config()
    store = _load_store()
    _load_default_watchlist_if_empty(store)

    repos = store.list_repos()
    if not repos:
        typer.echo(render_error("no_repos"))
        raise typer.Exit(1)

    all_entries = store.query_changes()
    if not all_entries and not json_out:
        typer.echo(render_error("no_changes"))
        raise typer.Exit(0)

    since_dt: datetime | None = None
    _cursor_active = False
    if since is not None:
        since_dt = datetime.fromisoformat(since)
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=timezone.utc)
    elif not json_out:
        since_dt = store.get_last_pulse_at()
        if since_dt is None:
            since_dt = datetime.now(timezone.utc) - timedelta(
                days=config.default_since_days
            )
        else:
            _cursor_active = True

    category_filter = None
    if category is not None:
        try:
            category_filter = Category(category)
        except ValueError:
            typer.echo(f"Error: unknown category {category!r}")
            raise typer.Exit(1)

    changes = store.query_changes(
        repo=repo, from_date=since_dt, category=category_filter
    )
    if not changes and not json_out:
        if _cursor_active and all_entries:
            relative = _format_relative_time(since_dt)
            typer.echo(
                f"All caught up — no new changes since {relative}.\n"
                f"Run 'changes pulse --since YYYY-MM-DD' to see older entries."
            )
            raise typer.Exit(0)
        typer.echo(render_error("no_changes"))
        raise typer.Exit(1)

    total_changes = len(changes)

    # Sort newest-first, then bucket by priority and slice before enrichment so
    # that enrich_all() (which may launch subprocesses) only processes the
    # entries that will actually be rendered.
    changes.sort(key=lambda e: e.timestamp, reverse=True)
    buckets: dict[Priority, list] = {
        Priority.urgent: [],
        Priority.act: [],
        Priority.review: [],
    }
    for e in changes:
        p = assign_priority(e)
        if p in buckets:
            buckets[p].append(e)
    for bucket in buckets.values():
        bucket.sort(
            key=lambda e: (
                _CATEGORY_WEIGHT.get(
                    e.category.value, 99
                ),  # unknown categories sort last
                -e.timestamp.timestamp(),
            ),
        )
    sliced = (
        buckets[Priority.urgent]
        + buckets[Priority.act][:limit]
        + buckets[Priority.review][:limit]
    )

    try:
        frames = asyncio.run(enrich_all(sliced))
    except AuthError as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)

    opts = PulseOptions(
        since=since_dt,
        repo=repo,
        category=category,
        plain=plain,
        limit=limit,
        json_out=json_out,
    )

    timestamps = [c.timestamp for c in changes]
    meta = PulseMeta(
        total_changes=total_changes,
        synced_repos=len(repos),
        oldest_timestamp=min(timestamps) if timestamps else None,
        newest_timestamp=max(timestamps) if timestamps else None,
        truncated=False,
    )

    console.print(
        render_pulse(frames, opts, meta, encoding=console.encoding),
        markup=False,
        highlight=False,
    )

    if not json_out:
        store.set_last_pulse_at(datetime.now(timezone.utc))

    if not config.model and not json_out:
        typer.echo(
            "  [hint] No LLM configured — summaries use keyword heuristics only."
            " Run 'changes setup' to enable."
        )


@app.command()
def resources(
    entry_id: str = typer.Argument(..., help="Change entry ID"),
) -> None:
    """Show discovered resources (docs, migration guides) for a change entry."""
    store = _load_store()
    entry = store.get_change_by_id(entry_id)
    if entry is None:
        typer.echo(f"Error: no entry with ID {entry_id}")
        raise typer.Exit(1)
    found = asyncio.run(discover_resources(entry))
    if found:
        for resource in found:
            typer.echo(f"  {resource.label}: {resource.url}")
    else:
        typer.echo("No resources found for this entry.")


def _package_name_for_entry(entry) -> str:  # type: ignore[no-untyped-def]
    """Derive the Python import name for a change entry's package."""
    return (
        entry.metadata.get("package_name")
        or entry.repo.split("/")[-1].replace("-", "_").lower()
    )


@app.command()
def open(
    entry_id: str = typer.Argument(..., help="Change entry ID"),
) -> None:
    """Open the change entry URL in the default browser."""
    store = _load_store()
    entry = store.get_change_by_id(entry_id)
    if entry is None:
        typer.echo(f"Error: no entry with ID {entry_id}")
        raise typer.Exit(1)
    typer.launch(entry.url)


@app.command()
def issue(
    entry_id: str = typer.Argument(..., help="Change entry ID"),
) -> None:
    """Draft and create a tracking issue for a change entry."""
    from src.summarize import extract_tldr

    store = _load_store()
    entry = store.get_change_by_id(entry_id)
    if entry is None:
        typer.echo(f"Error: no entry with ID {entry_id}")
        raise typer.Exit(1)

    config = load_config()
    tldr, _ = asyncio.run(
        extract_tldr(entry.description, model=config.model, title=entry.title)
    )
    body = f"{tldr}\n\nSource: {entry.url}"
    repo = entry.repo
    title = entry.title

    typer.echo(f"Title: {title}")
    typer.echo(f"Body:\n{body}")
    confirm = typer.confirm(f"Create issue on {repo}?", default=False)
    if not confirm:
        typer.echo("Aborted.")
        return

    result = subprocess.run(
        ["gh", "issue", "create", "--repo", repo, "--title", title, "--body", body],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        typer.echo(f"Error: {result.stderr.strip()}")
        raise typer.Exit(1)

    issue_url = result.stdout.strip()
    if not issue_url.startswith("https://"):
        typer.echo(f"Warning: unexpected output from gh issue create: {issue_url!r}")
    else:
        typer.echo(issue_url)
        store.update_change_metadata(entry.id, "issue_url", issue_url)


@app.command()
def check(
    entry_id: str = typer.Argument(..., help="Change entry ID"),
) -> None:
    """Search the local project for imports of the changed package."""
    store = _load_store()
    entry = store.get_change_by_id(entry_id)
    if entry is None:
        typer.echo(f"Error: no entry with ID {entry_id}")
        raise typer.Exit(1)

    name = _package_name_for_entry(entry)

    cwd = Path(".")
    matches: list[str] = []
    import_pattern = re.compile(rf"import {re.escape(name)}\b|from {re.escape(name)}\b")
    for py_file in sorted(cwd.rglob("*.py")):
        try:
            for lineno, line in enumerate(
                py_file.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                if import_pattern.search(line):
                    matches.append(f"{py_file}:{lineno}: {line.strip()}")
        except OSError:
            continue

    if matches:
        for match in matches:
            typer.echo(match)
    else:
        typer.echo(f"No imports of {name} found in this project.")


@app.command()
def security(
    entry_id: str = typer.Argument(..., help="Change entry ID"),
) -> None:
    """Query GitHub security advisories for the changed package."""
    store = _load_store()
    entry = store.get_change_by_id(entry_id)
    if entry is None:
        typer.echo(f"Error: no entry with ID {entry_id}")
        raise typer.Exit(1)

    name = _package_name_for_entry(entry)

    try:
        result = subprocess.run(
            ["gh", "api", f"/advisories?ecosystem=pip&package={name}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except FileNotFoundError:
        typer.echo("Error: gh CLI is not installed or not found in PATH.")
        raise typer.Exit(1)

    if result.returncode != 0:
        typer.echo(f"Error querying advisories: {result.stderr.strip()}")
        raise typer.Exit(1)

    try:
        advisories = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        typer.echo("Error: could not parse advisory response.")
        raise typer.Exit(1)

    if not advisories:
        typer.echo(f"No known advisories for {name}.")
        return

    for adv in advisories:
        ghsa_id = adv.get("ghsa_id", "unknown")
        severity = adv.get("severity", "unknown")
        summary = adv.get("summary", "")
        typer.echo(f"{ghsa_id}  [{severity}]  {summary}")


@app.command()
def deps(
    repo: str = typer.Argument(..., help="OWNER/REPO to check dependencies for"),
    full: bool = typer.Option(
        False, "--full", help="Show all priorities and untracked deps"
    ),
    ecosystem: Optional[str] = typer.Option(
        None, "--ecosystem", help="Filter by ecosystem (e.g. pip, npm)"
    ),
    since: Optional[str] = typer.Option(
        None,
        "--since",
        help="Show changes after DATE. Defaults to 90 days ago.",
    ),
    watch: bool = typer.Option(
        False, "--watch", help="Add matched dependency repos to the watchlist"
    ),
) -> None:
    """Show dependency change pulse for a repository via SBOM cross-reference."""
    since_dt: datetime | None = None
    if since is not None:
        since_dt = datetime.fromisoformat(since)
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=timezone.utc)

    store = _load_store()
    _load_default_watchlist_if_empty(store)

    try:
        result = asyncio.run(
            build_dep_pulse(
                repo,
                store,
                since=since_dt,
                ecosystem=ecosystem,
                full=full,
                auto_watch=watch,
            )
        )
    except SbomFetchError as exc:
        msg = str(exc)
        if "gh CLI not found" in msg:
            typer.echo("Error: gh CLI not found. Install from https://cli.github.com")
        else:
            typer.echo(f"Error: could not fetch SBOM for {repo} — {msg}")
        raise typer.Exit(1)

    window_label = (
        f"since {since_dt.date()}" if since_dt is not None else "last 90 days"
    )
    typer.echo(
        f"Dependencies of {repo}: {result.total_deps} total,"
        f" {result.matched_deps} tracked, {result.unmatched_deps} not tracked"
        f" ({window_label})"
    )

    for added_repo in result.watched_repos:
        typer.echo(f"Added to watchlist: {added_repo}")

    if result.matched_deps == 0:
        typer.echo(
            f"No tracked dependencies found. Use --full to see all {result.total_deps} packages."
        )
        raise typer.Exit(0)

    # Group frames by priority for display
    buckets: dict[Priority, list] = {
        Priority.urgent: [],
        Priority.act: [],
        Priority.review: [],
        Priority.ignore: [],
    }
    for frame in result.frames:
        buckets[frame.priority].append(frame)

    _PRIORITY_LABELS = {
        Priority.urgent: "Urgent",
        Priority.act: "Act",
        Priority.review: "Review",
        Priority.ignore: "Ignore",
    }

    shown_any = False
    priorities_to_show = (
        list(buckets.keys()) if full else [Priority.urgent, Priority.act]
    )

    for priority in priorities_to_show:
        frames_in_bucket = buckets[priority]
        if not frames_in_bucket:
            continue
        shown_any = True
        label = _PRIORITY_LABELS[priority]
        typer.echo(f"\n-- {label} --")
        for frame in frames_in_bucket:
            category_tag = f"[{frame.category.value.upper()}]"
            typer.echo(f"{category_tag} {frame.title}")
            typer.echo(f"  {frame.url}")

    if not shown_any:
        typer.echo("No changes at Urgent or Act priority. Use --full to see all.")
    elif not full:
        has_lower = any(buckets[p] for p in (Priority.review, Priority.ignore))
        if has_lower:
            typer.echo(
                "\nAdditional changes at Review or lower priority exist. Use --full to see all."
            )

    if full and result.untracked:
        typer.echo(f"\n-- Not tracked ({len(result.untracked)} packages) --")
        purls = ", ".join(p.purl for p in result.untracked[:20])
        if len(result.untracked) > 20:
            purls += ", ..."
        typer.echo(f"  {purls}")
        typer.echo("  Tip: changes watch add <owner/repo> to track a package")
