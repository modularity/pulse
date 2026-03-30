"""Dependency pulse: SBOM fetch, PURL parsing, and dep-change cross-reference."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from src.enrich import enrich_all
from src.models import DecisionFrame, Priority, WatchlistEntry
from src.store import FileStore


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class SbomFetchError(Exception):
    """Raised when the SBOM cannot be fetched via gh CLI."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class DepPackage:
    name: str  # normalized package name (lowercase, hyphens → underscores)
    ecosystem: str  # "pypi", "npm", "nuget", …
    version: str | None
    purl: str  # raw PURL string


@dataclass
class DepPulseResult:
    target_repo: str
    total_deps: int
    matched_deps: int
    unmatched_deps: int
    frames: list[DecisionFrame]  # enriched, sorted by priority then timestamp
    untracked: list[DepPackage]  # only populated when full=True
    ecosystem_filter: str | None
    watched_repos: list[str]  # repos added to watchlist when auto_watch=True


# ---------------------------------------------------------------------------
# SBOM fetching
# ---------------------------------------------------------------------------


def fetch_sbom(repo: str) -> dict:
    """Run ``gh api /repos/{repo}/dependency-graph/sbom`` and return the SPDX dict.

    Raises :class:`SbomFetchError` on non-zero exit or JSON parse failure.
    """
    try:
        result = subprocess.run(
            ["gh", "api", f"/repos/{repo}/dependency-graph/sbom"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise SbomFetchError("gh CLI not found. Install from https://cli.github.com")

    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        _AUTH_SIGNALS = ("401", "Bad credentials", "not logged in", "unauthenticated")
        if any(s in stderr for s in _AUTH_SIGNALS):
            raise SbomFetchError(
                "gh CLI is not authenticated. Run `gh auth login` and try again."
            )
        _RATE_LIMIT_SIGNALS = ("rate limit exceeded", "429", "secondary rate limit")
        if any(s in stderr for s in _RATE_LIMIT_SIGNALS):
            raise SbomFetchError(
                "GitHub API rate limit exceeded. Wait a few minutes and try again, "
                "or set GITHUB_TOKEN to increase your rate limit to 5,000 req/hr."
            )
        raise SbomFetchError(f"could not fetch SBOM for {repo} — {stderr}")

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise SbomFetchError(f"JSON parse error: {exc}") from exc


# ---------------------------------------------------------------------------
# PURL parsing
# ---------------------------------------------------------------------------


def _normalize_name(name: str) -> str:
    return name.lower().replace("-", "_")


def _parse_purl(purl: str) -> tuple[str, str, str | None]:
    """Parse ``pkg:{ecosystem}/{name}@{version}`` → (ecosystem, name, version).

    Returns ("", purl, None) when the PURL cannot be parsed.
    """
    if not purl.startswith("pkg:"):
        return "", purl, None
    rest = purl[4:]  # strip "pkg:"
    if "/" not in rest:
        return "", purl, None
    ecosystem, remainder = rest.split("/", 1)
    # remainder may be "namespace/name@version" for npm-style packages
    # We take the last segment of any slash-separated path as the name
    name_version = remainder.rsplit("/", 1)[-1]
    if "@" in name_version:
        name, version = name_version.rsplit("@", 1)
        # strip any PURL qualifiers/sub-path after the version
        version = version.split("?")[0].split("#")[0] or None
    else:
        name = name_version
        version = None
    return ecosystem, name, version


def parse_sbom_packages(sbom: dict, target_repo: str | None = None) -> list[DepPackage]:
    """Extract :class:`DepPackage` objects from an SPDX SBOM response.

    Skips the root package (the repository itself).
    """
    spdx = sbom.get("sbom", sbom)  # unwrap {"sbom": {...}} if present
    packages = spdx.get("packages", [])

    # Determine the root SPDXID to skip
    root_id: str | None = None
    document_describes = spdx.get("documentDescribes", [])
    if document_describes:
        root_id = document_describes[0]

    results: list[DepPackage] = []
    for pkg in packages:
        spdx_id: str = pkg.get("SPDXID", "")

        # Skip root package identified by SPDXID prefix
        if spdx_id.startswith("SPDXRef-com.github"):
            continue
        if root_id and spdx_id == root_id:
            continue

        # Skip if the package name matches the target repo's short name
        if target_repo:
            repo_short = target_repo.split("/")[-1]
            pkg_name_raw = pkg.get("name", "")
            if _normalize_name(pkg_name_raw) == _normalize_name(repo_short):
                continue

        # Find PURL in externalRefs
        purl: str | None = None
        for ref in pkg.get("externalRefs", []):
            if ref.get("referenceType") == "purl":
                purl = ref.get("referenceLocator", "")
                break

        if not purl:
            continue

        ecosystem, raw_name, version = _parse_purl(purl)
        if not ecosystem:
            continue

        results.append(
            DepPackage(
                name=_normalize_name(raw_name),
                ecosystem=ecosystem,
                version=version,
                purl=purl,
            )
        )

    return results


# ---------------------------------------------------------------------------
# Package-to-watchlist matching
# ---------------------------------------------------------------------------


def match_packages_to_watchlist(
    packages: list[DepPackage],
    watchlist: list[WatchlistEntry],
) -> tuple[list[tuple[DepPackage, WatchlistEntry]], list[DepPackage]]:
    """Match dependency packages against the watchlist.

    Matching strategy (first match wins per package):
    1. Watchlist repo name (part after ``/``) normalized → equals package name.
    2. Watchlist alias normalized → equals package name.

    Returns ``(matched, unmatched)``.
    """
    matched: list[tuple[DepPackage, WatchlistEntry]] = []
    unmatched: list[DepPackage] = []

    for pkg in packages:
        found: WatchlistEntry | None = None
        for entry in watchlist:
            repo_short = _normalize_name(entry.repo.split("/")[-1])
            if repo_short == pkg.name:
                found = entry
                break
            if entry.alias and _normalize_name(entry.alias) == pkg.name:
                found = entry
                break
        if found:
            matched.append((pkg, found))
        else:
            unmatched.append(pkg)

    return matched, unmatched


# ---------------------------------------------------------------------------
# Priority ordering
# ---------------------------------------------------------------------------

_PRIORITY_ORDER: dict[Priority, int] = {
    Priority.urgent: 0,
    Priority.act: 1,
    Priority.review: 2,
    Priority.ignore: 3,
}


def _sort_frames(frames: list[DecisionFrame]) -> list[DecisionFrame]:
    return sorted(
        frames,
        key=lambda f: (_PRIORITY_ORDER.get(f.priority, 99), -(f.timestamp.timestamp())),
    )


# ---------------------------------------------------------------------------
# Dep pulse assembly
# ---------------------------------------------------------------------------

_DEFAULT_SINCE_DAYS = 90


async def build_dep_pulse(
    repo: str,
    store: FileStore,
    since: datetime | None = None,
    ecosystem: str | None = None,
    full: bool = False,
    model: str | None = None,
    auto_watch: bool = False,
) -> DepPulseResult:
    """Fetch the SBOM for *repo*, cross-reference with the store, and enrich changes."""
    effective_since = (
        since
        if since is not None
        else datetime.now(timezone.utc) - timedelta(days=_DEFAULT_SINCE_DAYS)
    )
    sbom = fetch_sbom(repo)
    packages = parse_sbom_packages(sbom, target_repo=repo)

    if ecosystem:
        packages = [p for p in packages if p.ecosystem.lower() == ecosystem.lower()]

    watchlist = store.list_repos()
    matched, unmatched = match_packages_to_watchlist(packages, watchlist)

    watched_repos: list[str] = []
    seen: set[str] = set()
    all_changes = []
    for _pkg, entry in matched:
        if auto_watch and entry.repo not in seen:
            store.add_repo(WatchlistEntry(repo=entry.repo, source=entry.source))
            watched_repos.append(entry.repo)
            seen.add(entry.repo)
        changes = store.query_changes(repo=entry.repo, from_date=effective_since)
        all_changes.extend(changes)

    frames = await enrich_all(all_changes, model=model)
    frames = _sort_frames(frames)

    if not full:
        frames = [f for f in frames if f.priority in (Priority.urgent, Priority.act)]

    return DepPulseResult(
        target_repo=repo,
        total_deps=len(packages),
        matched_deps=len(matched),
        unmatched_deps=len(unmatched),
        frames=frames,
        untracked=unmatched if full else [],
        ecosystem_filter=ecosystem,
        watched_repos=watched_repos,
    )
