# Getting Started with Pulse

Pulse keeps you current on the repos that matter. This is a first-time user guide: from a fresh clone to your first `changes pulse` output.

---

## 1 — Prerequisites

Complete this checklist before running the service:

- [ ] Python 3.11+ installed: `python --version`
- [ ] `gh` CLI installed and authenticated: `gh auth status` *(Optional — required only for `changes deps`. Install from [cli.github.com](https://cli.github.com) and run `gh auth login`.)*
- [ ] Git installed: `git --version`
- [ ] GitHub Copilot subscription (required only if using the agent workflow — see [AGENTS.md](AGENTS.md))
- [ ] *(Optional)* `GITHUB_TOKEN` — unauthenticated requests are rate-limited to 60 req/hr; a personal access token (no scopes needed for public repos) raises this to 5,000 req/hr. Set via `export GITHUB_TOKEN=ghp_...` (macOS/Linux) or `$env:GITHUB_TOKEN="ghp_..."` (PowerShell).

---

## 2 — First run

### Step 1 — Clone the repo

```bash
git clone https://github.com/YOUR_ORG/pulse
```

### Step 2 — Enter the directory

```bash
cd pulse
```

### Step 3 — Create and activate a virtual environment

```bash
python -m venv .venv
```

Activate it:

- **Windows:** `.venv\Scripts\Activate.ps1`
- **macOS/Linux:** `source .venv/bin/activate`

### Step 4 — Install dependencies

```bash
pip install -e ".[dev]"
```

### Step 5 — Initialize the local store

```bash
changes setup
```

Initializes the local store with the default watchlist and runs an initial sync of all default watchlist repos.

### Step 6 — Confirm which repos are tracked

```bash
changes watch list
```

Confirms which repos are on the watchlist and shows their last-synced time.

### Step 7 — View the change feed

```bash
changes pulse
```

`changes pulse` groups recent releases into priority buckets — **Urgent**, **Act**, and **Review** — based on a score derived from labels (e.g. `security`, `breaking`), keywords in the release body, and recency. Items with the highest scores appear first within each bucket.

The output depends entirely on what has been synced into your local store. On a fresh store with no recent releases, the feed may appear sparse or empty — this is expected. Run `changes sync` (or `changes deps`) to populate the store before viewing the feed.

To configure priority scoring or add repos, see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 3 — Next steps

### Validate the watchlist

```bash
changes watch validate
```

Checks each watched repository by making a lightweight HTTP request and prints one line per repo. A `✓` means the repo responded normally; `✗` means it returned 404 (dead or renamed); `⟳` means the repo has been redirected to a new location. Repos marked `✗` produce 0 entries and can be removed with `changes watch rm OWNER/REPO`.

### Inspect sync status

```bash
changes watch list
```

Prints a table with four columns: **REPO**, **ALIAS**, **LAST SYNCED**, and **ENTRIES**. **LAST SYNCED** shows how long ago the last sync ran (for example, "3 hours ago"). **ENTRIES** is the number of change-feed entries currently stored for that repo. A repo showing `0 entries` after a successful sync either has no releases or tags yet, or may need to be validated with `changes watch validate`.

### Cross-reference dependencies (optional)

If your project has a CycloneDX or SBOM file, run:

```bash
changes deps OWNER/REPO
```

Replace `OWNER/REPO` with one of your own project repositories. The command reads the SBOM, maps your direct dependencies against the repos currently in your change feed, and prints a prioritised view of relevant entries. This step requires a `GITHUB_TOKEN` with read access to the target repo.

---

## 4 — If something goes wrong

| Problem | Symptom | Fix |
|---------|---------|-----|
| Store not initialized | `changes pulse` exits with missing store error | Run `changes setup` first |
| `gh` not authenticated | `changes deps` exits with auth error | Run `gh auth login` |
| `GITHUB_TOKEN` not set | `changes deps` exits with missing token error | Run `export GITHUB_TOKEN=$(gh auth token)` (macOS/Linux) or `$env:GITHUB_TOKEN = $(gh auth token)` (Windows) |
| Rate limit hit | Any command exits with rate limit error | Wait 60 seconds, or set a PAT with higher rate limit |

---

## 5 — Start fresh

Wipe the local store and start over:

```bash
# macOS/Linux
rm ~/.local/share/pulse/store.json

# Windows
Remove-Item "$env:USERPROFILE\.local\share\pulse\store.json"

changes setup
```

---

*To contribute using the agent workflow, see [AGENTS.md](AGENTS.md).*
