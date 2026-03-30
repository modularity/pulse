from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime

import httpx


class RateLimitError(Exception):
    """Raised when the GitHub API rate limit is exceeded (429 or rate-limited 403)."""


class AuthError(Exception):
    """Raised when the GitHub API returns a 401 Unauthorized response."""


class TimeoutError(Exception):
    """Raised when a GitHub API request times out."""


client = httpx.AsyncClient(
    base_url="https://api.github.com",
    headers={"Accept": "application/vnd.github+json"},
    follow_redirects=True,
    timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=5.0),
)


def _auth_headers() -> dict[str, str]:
    """Return an Authorization header dict if GITHUB_TOKEN is set, else empty."""
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}


MAX_PAGES = int(os.environ.get("GITHUB_MAX_PAGES", "20"))
_PER_PAGE = 100


def _parse_next_link(link_header: str) -> str | None:
    """Return the URL for rel="next" from a GitHub Link header, or None."""
    for part in link_header.split(","):
        segments = part.strip().split(";")
        if len(segments) < 2:
            continue
        url = segments[0].strip().strip("<>")
        for rel in segments[1:]:
            if rel.strip() == 'rel="next"':
                return url
    return None


async def _paginate(
    url: str,
    params: dict,
    max_pages: int | None = None,
    stop_early: Callable[[list[dict]], bool] | None = None,
) -> list[dict]:
    """Fetch all pages from a paginated GitHub API endpoint.

    Follows ``Link: rel="next"`` headers until exhausted or *max_pages* is
    reached.  An optional *stop_early* callable receives each page's items and
    may return ``True`` to halt before the next page is fetched.

    Args:
        url: Initial URL (relative to the client's base_url).
        params: Query parameters for the first request.
        max_pages: Maximum number of pages to fetch (default: MAX_PAGES).
        stop_early: Optional callable; receives a page's item list and returns
            ``True`` to stop pagination after that page.

    Returns:
        Aggregated list of items from all fetched pages.
    """
    limit = MAX_PAGES if max_pages is None else max_pages
    results: list[dict] = []
    next_url: str | None = url
    current_params: dict | None = params

    for _ in range(limit):
        if next_url is None:
            break
        try:
            resp = await client.get(
                next_url, params=current_params, headers=_auth_headers()
            )
        except httpx.TimeoutException:
            raise TimeoutError(
                f"Request timed out fetching {next_url}. The repo may be temporarily unavailable."
            )
        if resp.status_code == 429 or (
            resp.status_code == 403 and "rate limit" in resp.text.lower()
        ):
            raise RateLimitError(
                f"GitHub API rate limit exceeded. "
                f"Set GITHUB_TOKEN to raise limit to 5,000 req/hr. "
                f"Resets at: {resp.headers.get('x-ratelimit-reset', 'unknown')}"
            )
        if resp.status_code == 401:
            raise AuthError(
                "GitHub API returned 401. Check that GITHUB_TOKEN is valid and not expired."
            )
        if resp.status_code == 404:
            break
        if resp.status_code != 200:
            resp.raise_for_status()
        page_items: list[dict] = resp.json()
        results.extend(page_items)

        # Subsequent pages encode all params in the Link URL — don't re-send.
        current_params = None

        if stop_early is not None and stop_early(page_items):
            break

        next_url = _parse_next_link(resp.headers.get("link", ""))

    return results


async def check_repo(repo: str) -> tuple[int, str | None]:
    """Check whether a GitHub repository exists and detect renames.

    Makes a HEAD request with ``follow_redirects=False`` so that 301 redirects
    are surfaced rather than silently followed.

    Args:
        repo: Repository in owner/name format.

    Returns:
        A tuple ``(status_code, redirect_target)`` where *redirect_target* is
        the new ``owner/name`` parsed from the ``Location`` header on a 301,
        or ``None`` for any other status code.
    """
    async with httpx.AsyncClient(follow_redirects=False) as fresh_client:
        resp = await fresh_client.head(f"https://api.github.com/repos/{repo}")

    redirect_target: str | None = None
    if resp.status_code == 301:
        location = resp.headers.get("location", "")
        # Location is like https://api.github.com/repos/new-owner/new-repo
        prefix = "https://api.github.com/repos/"
        if location.startswith(prefix):
            redirect_target = location[len(prefix) :]

    return resp.status_code, redirect_target


async def fetch_releases(repo: str, since: datetime | None) -> list[dict]:
    """Fetch published releases from a GitHub repository.

    Args:
        repo: Repository in owner/name format.
        since: If provided, only return releases published after this datetime.

    Returns:
        List of raw release dicts from the GitHub API.
    """
    releases = await _paginate(
        f"/repos/{repo}/releases",
        params={"per_page": _PER_PAGE},
    )
    if since is not None:
        releases = [
            r
            for r in releases
            if r.get("published_at")
            and datetime.fromisoformat(r["published_at"]) >= since
        ]
    return releases


async def fetch_rate_limit(token: str | None = None) -> dict:
    """Fetch the current GitHub API rate-limit state.

    Args:
        token: Optional GitHub token to inject as a request-level
            ``Authorization`` header.  When ``None``, ``_auth_headers()`` is
            used so the runtime-set ``GITHUB_TOKEN`` env var is picked up.

    Returns:
        The ``rate`` object from ``GET /rate_limit``:
        ``{"limit": 5000, "remaining": 4823, "reset": 1741234567, "used": 177}``.
        Returns ``{}`` on any error (network, auth) — best-effort, never raises.
    """
    try:
        request_headers = (
            {"Authorization": f"Bearer {token}"}
            if token is not None
            else _auth_headers()
        )
        resp = await client.get("/rate_limit", headers=request_headers)
        if resp.status_code != 200:
            return {}
        data = resp.json()
        return data.get("rate", {})
    except Exception:
        return {}


async def fetch_merged_prs(repo: str, since: datetime | None) -> list[dict]:
    """Fetch recently merged pull requests from a GitHub repository.

    Args:
        repo: Repository in owner/name format.
        since: If provided, only return pull requests merged after this datetime.

    Returns:
        List of raw pull request dicts from the GitHub API that have been merged.
    """

    def _all_older_than_since(page: list[dict]) -> bool:
        """Stop early when every item on the page pre-dates *since*."""
        if since is None or not page:
            return False
        return all(
            not item.get("merged_at")
            or datetime.fromisoformat(item["merged_at"]) < since
            for item in page
        )

    pulls = await _paginate(
        f"/repos/{repo}/pulls",
        params={
            "state": "closed",
            "sort": "updated",
            "direction": "desc",
            "per_page": _PER_PAGE,
        },
        stop_early=_all_older_than_since,
    )
    merged = []
    for pr in pulls:
        merged_at = pr.get("merged_at")
        if not merged_at:
            continue
        if since is not None and datetime.fromisoformat(merged_at) < since:
            continue
        merged.append(pr)
    return merged
