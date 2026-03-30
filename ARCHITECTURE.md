# Architecture

## Component Diagram

```
                 ┌──────────────────────────────────────────────────────┐
                 │                Typer CLI (src/cli.py)                │
                 │  sync │ watch add/rm/list/validate │ pulse │ setup │ status   │
                 │       open / check / issue / security / resources / deps       │
                 └────────────────────────┬─────────────────────────────┘
                                          │
              ┌───────────────────────────┼───────────────────────────┐
              │                           │                           │
       ┌──────▼───────┐           ┌───────▼───────┐         ┌────────▼───────┐
       │   sync.py    │           │   enrich.py   │         │   store.py     │
       │ (sync_repo)  │           │ (enrich_all)  │         │  (FileStore)   │
       └──────┬───────┘           └───────┬───────┘         └────────┬───────┘
              │                   ┌───────┴────────────┐             │
       ┌──────▼────────────┐      │  priority.py       │    ~/.local/share/
       │  github_client.py │      │  summarize.py      │    pulse/
       │  (GitHubClient)   │      │  resources.py      │    store.json
       └──────┬────────────┘      │  render.py         │
              │ HTTP              │  actions/rules.py  │
       ┌──────▼────────────┐      └────────────────────┘
       │  GitHub REST API  │
       └───────────────────┘
```

## Module Responsibilities

| Module | Purpose |
|---|---|
| **cli.py** | Typer app entry point; registers all commands (`sync`, `watch`, `pulse`, `setup`, `status`, `open`, `check`, `issue`, `security`, `resources`, `deps`). `watch validate` makes a lightweight GitHub API call per watchlist entry to check for dead/renamed repos; no store writes. `watch list` highlights repos whose last sync failed: the ENTRIES cell turns red ("0 (sync failed)") and a dim error-message row is appended below; repos that synced successfully with 0 entries show `0 (no releases)` (dimmed), while repos that have never synced show `0`. `setup()` post-sync tip: after initial sync, if any repo has 0 entries, prints a tip directing the user to `changes watch validate`. `_sync_one()` in both `sync()` and `setup()` retries on `TimeoutError`, `httpx.TimeoutException`, and 5xx `HTTPStatusError` up to 3 times with exponential back-off (0 s, 2 s, 4 s); `RateLimitError` and `AuthError` propagate immediately; non-transient errors fail fast. `status` calls `watch list` and then prints a count of repos that have a non-null `last_sync_error`. `deps` cross-references the GitHub Dependency Graph SBOM against the watchlist. `_sym()` guards all Unicode chrome for cp1252 safety. `_CATEGORY_WEIGHT` dict drives secondary sort in `pulse()` (category severity first, then recency within a category). |
| **config.py** | `AppConfig` (store_path, model, github_token); reads/writes `config.toml` via `load_config` / `save_config`. |
| **models.py** | Pydantic models and enums: `WatchlistEntry`, `ChangeEntry`, `DecisionFrame`, `Category`, `Priority`, `SourceType`, `Confidence`. `WatchlistEntry` carries `last_sync_error` (str \| None) and `last_sync_error_at` (datetime \| None) that record the most recent sync failure for a repo. |
| **store.py (`FileStore`)** | JSON-backed persistent store (`store.json`); watchlist CRUD, change-feed upserts and filtered queries, deduplication. `update_sync_error(repo, error, dt)` persists a sync failure message and timestamp on the matching `WatchlistEntry`; `add_changes()` clears those fields on a successful sync. `count_for_repo(repo: str) -> int` — returns the count of `ChangeEntry` records in the store matching the given repo slug; used by `setup()` to detect zero-entry repos after initial sync. |
| **github_client.py** | Async HTTP wrapper around the GitHub REST API (releases and merged PRs). Authenticates via `GITHUB_TOKEN`. |
| **sync.py** | `sync_repo()` — fetch → normalize → categorize → `store.add_changes()` pipeline. |
| **category.py** | `categorize(labels, title)` — heuristic classifier mapping PR labels and title keywords to `Category`. |
| **priority.py** | `assign_priority(entry)` → `Priority` (urgent / act / review / ignore). |
| **enrich.py** | `enrich_all(entries)` — builds `DecisionFrame` objects in parallel: priority + TL;DR + actions + resource links. |
| **summarize.py** | `extract_tldr(description, model)` → `(str, Confidence)`; calls an LLM if configured, falls back to heuristic stripping. |
| **render.py** | `render_pulse(frames, opts, meta)` → ANSI terminal string; supports plain mode and JSON output. Routed through `console.print(..., markup=False, highlight=False)` for pipe safety. `_encode_safe()` strips or replaces characters that cannot be encoded on the active terminal (e.g., cp1252) before writing TL;DR content. |
| **resources.py** | `discover_resources(entry)` → list of linked docs and migration guide `Resource` objects. |
| **actions/rules.py** | `recommend_actions(category, priority)` — returns action strings from `src/data/action_rules.json`. |
| **deps.py** | `build_dep_pulse(repo, store, ...)` — fetches the GitHub Dependency Graph SBOM for a repo via `gh` CLI subprocess, parses PURLs, cross-references packages against the watchlist, and returns enriched `DecisionFrame` objects for matched dependencies. |

## Data Flow: `changes sync`

```
1. changes sync [--repo OWNER/REPO] [--since DATE]
       │
2.     ▼  cli.py loads FileStore; seeds default watchlist if empty; resolves GitHub token
       │
3.     ▼  calls sync_repo(repo, since, store) for each watchlisted repo (semaphore: 5)
       │
4.     ├─► github_client.fetch_releases(repo, since)   ──► GitHub API
       ├─► github_client.fetch_merged_prs(repo, since) ──► GitHub API
       │
5.     ▼  sync.py normalizes each event → ChangeEntry; runs category.categorize()
       │
6.     ▼  store.add_changes(entries)  → deduplicates by ID, persists to store.json
            (also clears last_sync_error / last_sync_error_at on the WatchlistEntry)
       │
7.     ▼  on timeout or unexpected exception:
            store.update_sync_error(repo, error_str, now)
            → persists error message + timestamp on the WatchlistEntry for display
               in `watch list` and `status`
            On `TimeoutError`, `httpx.TimeoutException`, or 5xx `HTTPStatusError`:
            retries up to 3 times with exponential back-off (0 s, 2 s, 4 s) before
            recording error; `RateLimitError` and `AuthError` propagate immediately;
            non-transient 4xx errors fail fast without retry.
       │
8.     ▼  prints per-repo count; prints total summary
```

## Data Flow: `changes pulse`

```
1. changes pulse [--repo OWNER/REPO] [--since DATE] [--category CAT]
       │
2.     ▼  cli.py queries store.query_changes(repo, since, category)
       │    └─► if store is empty (no entries at all), prints:
       │         "No changes found. Run: changes sync to fetch latest data."
       │         and exits 0
       │    └─► if filtered query returns no results, prints the same hint
       │         and exits 1
       │
3.     ▼  enrich_all(changes):
       │    ├─► priority.assign_priority(entry)                  → Priority
       │    ├─► summarize.extract_tldr(description, model)       → (str, Confidence)
       │    ├─► resources.discover_resources(entry)              → [Resource]
       │    └─► actions.rules.recommend_actions(cat, priority)   → [str]
       │
4.     ▼  within each Priority bucket, secondary sort by _CATEGORY_WEIGHT
       │    (breaking_change < bugfix < deprecation < feature < other),
       │    then by recency descending within the same category
       │
5.     ▼  render_pulse(frames, opts, meta)  → terminal output (Urgent / Act / Review sections)
       │
6.     ▼  if config.model is unset, prints llm_unavailable footer notice
```

## Data Flow: Action commands (`open`, `check`, `issue`, `security`, `resources`)

```
1. changes <command> ENTRY_ID
       │
2.     ▼  cli.py loads FileStore; looks up entry by ID via store.get_change_by_id()
       │
3a.   [open]      typer.launch(entry.url)
3b.   [check]     scan local *.py files for import statements matching the package name
3c.   [issue]     summarize.extract_tldr() → draft body → gh issue create (via gh CLI)
3d.   [security]  gh api /advisories?ecosystem=pip&package=NAME
3e.   [resources] resources.discover_resources(entry) → print linked docs/migration guides
```

## Data Flow: `changes deps`

```
1. changes deps OWNER/REPO [--full] [--ecosystem ECO] [--since DATE]
       │
2.     ▼  cli.py loads FileStore; seeds default watchlist if empty
       │
3.     ▼  deps.build_dep_pulse(repo, store, ...)
       │    │
       │    ├─► subprocess: gh api /repos/OWNER/REPO/dependency-graph/sbom
       │    │        → GitHub Dependency Graph SBOM API (requires gh CLI + auth)
       │    │
       │    ├─► parse SBOM packages → PURL list (ecosystem + package name)
       │    │
       │    └─► cross-reference PURLs against watchlist entries
       │         → matched packages: fetch their ChangeEntry history from store
       │         → enrich_all(matched_entries) → DecisionFrame objects
       │
4.     ▼  cli.py groups DecisionFrames by Priority bucket; prints summary table
          "Dependencies of OWNER/REPO: N total, M tracked, K not tracked"
```


