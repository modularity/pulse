# Runbook — GitHub Change Feed Service

Operational reference for diagnosing and resolving common issues.

---

## 1. Sync returns empty results

### Symptoms

- `POST /sync` returns `{"synced": 0}` for one or all repos.
- `GET /changes` returns an empty list immediately after a sync.
- No new entries appear in the digest even though upstream repos have recent activity.

### Diagnosis

**Check the `since` date range.**
If a `since` query parameter was passed, the sync only ingests items published or merged *after* that timestamp. Confirm the value is set correctly (ISO 8601 UTC, e.g. `2026-01-01T00:00:00Z`). Omitting `since` fetches the most recent 30 items per repo.

```
POST /sync?since=2026-01-01T00:00:00Z        # scoped sync
POST /sync                                    # no date filter — fetches last 30 items
```

**Verify the repo is public.**
The client uses unauthenticated requests when `GITHUB_TOKEN` is not set. Private repos return a `404` or `401` from the GitHub API, which is surfaced as an `httpx.HTTPStatusError` and causes the sync for that repo to fail silently. Confirm the repo exists and is publicly accessible:

```
curl -s https://api.github.com/repos/<owner>/<name> | python -m json.tool | grep '"private"'
```

**Check GitHub rate limits.**
An unauthenticated client is limited to 60 requests per hour. If the quota is exhausted, all GitHub API calls return `403`. See entry **2** below for full rate-limit diagnosis.

**Confirm the repo is on the watchlist.**
`POST /sync?repo=<owner/name>` returns `404` if the repo is not in the watchlist.

```
GET /watchlist
```

### Resolution

- Correct the `since` timestamp or omit it entirely.
- Add a `GITHUB_TOKEN` to enable access to private repos and raise the rate limit to 5 000 requests/hour.
- Add the missing repo to the watchlist before syncing (see entry **4**).

---

## 2. GitHub rate limit exceeded

### Symptoms

- Sync responses return an HTTP `403` error logged to the console.
- `POST /sync` returns far fewer items than expected, or raises an unhandled `httpx.HTTPStatusError`.
- Error message from GitHub contains: `"API rate limit exceeded"` or `"403 Forbidden"`.

### Diagnosis

**Check remaining quota against the GitHub API meta endpoint:**

```
curl -s -I https://api.github.com/rate_limit \
  -H "Accept: application/vnd.github+json"
```

Key response headers to inspect:

| Header | Meaning |
|---|---|
| `X-RateLimit-Limit` | Total requests allowed per hour |
| `X-RateLimit-Remaining` | Requests left in the current window |
| `X-RateLimit-Reset` | Unix timestamp when the quota resets |
| `X-RateLimit-Used` | Requests consumed so far |

Convert the reset timestamp to a readable time:

```powershell
[DateTimeOffset]::FromUnixTimeSeconds(<reset_value>).LocalDateTime
```

**Determine whether a token is configured.**
The service reads `GITHUB_TOKEN` at startup in `src/github_client.py`. If the variable is absent, the client is unauthenticated (60 req/hour limit). Check with:

```powershell
echo $env:GITHUB_TOKEN
```

An empty or `$null` result means no token is configured.

### Resolution

1. **Add a `GITHUB_TOKEN` environment variable** before starting the service. A classic personal access token with no extra scopes is sufficient for public repos; add `repo` scope for private repos.

   ```powershell
   $env:GITHUB_TOKEN = "ghp_..."
   uvicorn src.main:app --reload --reload-exclude ".venv"
   ```

2. **For persistent deployments**, add the variable to your `.env` file or deployment environment secrets and restart the service. The token is picked up once at module import time (`src/github_client.py`, top-level `os.environ.get`), so a restart is required after adding or rotating it.

3. If the quota is genuinely exhausted and a token is already set, wait until the `X-RateLimit-Reset` time before triggering another sync.

---

## 3. Changes showing wrong category

### Symptoms

- `GET /changes` returns entries with `"category": "other"` when a more specific category is expected.
- A PR labelled `bug` is categorised as `feature`, or vice versa.
- A breaking-change release shows up as `"other"`.

### Diagnosis

**Understand the label-to-category mapping.**
Categorisation is performed in `src/category.py`. Labels are checked first; title keywords are used as a fallback. The full mapping is:

| GitHub label (case-insensitive) | Stored category |
|---|---|
| `bug`, `fix` | `bugfix` |
| `feature` | `feature` |
| `breaking`, `breaking-change` | `breaking_change` |
| `deprecation`, `deprecated` | `deprecation` |
| *(anything else)* | `other` |

**Verify that the labels exist on the PR in GitHub.**
Labels are read from the PR payload at sync time. Check the actual labels attached to a specific PR:

```
curl -s https://api.github.com/repos/<owner>/<name>/pulls/<pr_number> \
  -H "Accept: application/vnd.github+json" \
  | python -m json.tool | grep -A 5 '"labels"'
```

A PR with no matching labels — and a title that does not contain a mapping keyword — will always resolve to `"other"`.

**Inspect the stored change entry.**
Query the changes for the repo and examine the `metadata` field, which includes the raw label list captured at sync time:

```
GET /changes?repo=<owner/name>
```

Locate the entry by `title` or `url` and check its `category` value. If the category is wrong and the PR labels look correct, the sync may have run before the labels were applied.

### Resolution

- **If the label was applied after the last sync**: re-run sync for that repo. The change entry will be replaced with updated data.

  ```
  POST /sync?repo=<owner/name>
  ```

- **If the label name does not match any key in the mapping**: either update the label on GitHub to use a supported name (`bug`, `feature`, `breaking-change`, `deprecation`, `deprecated`, `fix`, `breaking`), or extend `label_map` in `src/category.py` to include the custom label.

- **If the title-keyword fallback is producing false positives**: add the affected label explicitly to the PR on GitHub and re-sync.

---

## 4. How to add a new repo to the watchlist

### Symptoms / Use case

You want the service to track releases and merged PRs for a repository that is not currently in `src/data/default_watchlist.json`.

### Diagnosis

Check the current watchlist to confirm the repo is not already present:

```
GET /watchlist
```

Repos seeded from `src/data/default_watchlist.json` at startup have `"source": "curated"`. Repos added via the API have `"source": "manual"`.

### Resolution

**Step 1 — Add the repo via the API.**

`repo` must be in `owner/name` format. `alias` is optional but recommended for readability in digests.

```
POST /watchlist
Content-Type: application/json

{
  "repo": "owner/repo-name",
  "alias": "Friendly Name"
}
```

Example using `curl`:

```
curl -s -X POST http://localhost:8000/watchlist \
  -H "Content-Type: application/json" \
  -d '{"repo": "owner/repo-name", "alias": "Friendly Name"}'
```

A `201 Created` response with the new `WatchlistEntry` confirms success.

**Step 2 — Verify the entry was added.**

```
curl -s http://localhost:8000/watchlist | python -m json.tool
```

Confirm that `owner/repo-name` appears in the array with `"source": "manual"`.

**Step 3 — Trigger a sync to ingest existing activity.**

```
curl -s -X POST "http://localhost:8000/sync?repo=owner/repo-name"
```

Optionally scope the sync to a specific date range:

```
curl -s -X POST "http://localhost:8000/sync?repo=owner/repo-name&since=2026-01-01T00:00:00Z"
```

**Step 4 — Confirm changes were ingested.**

```
curl -s "http://localhost:8000/changes?repo=owner/repo-name" | python -m json.tool
```

> **Note:** Manually added repos are held in memory and are lost on service restart. To persist a repo across restarts, add it to `src/data/default_watchlist.json` in `{ "repo": "owner/repo-name", "alias": "Friendly Name" }` format.
