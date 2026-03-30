from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import pytest
import respx

import src.github_client as github_client
from src.github_client import (
    AuthError,
    RateLimitError,
    TimeoutError,
    _auth_headers,
    _parse_next_link,
    fetch_rate_limit,
)

REPO = "owner/repo"

_RELEASES_PARAMS = {"per_page": 100}
_PULLS_PARAMS = {
    "state": "closed",
    "sort": "updated",
    "direction": "desc",
    "per_page": 100,
}
_BASE = "https://api.github.com"


@pytest.fixture(autouse=True)
def mock_api():
    with respx.mock(base_url=_BASE) as rsps:
        yield rsps


# ── _parse_next_link ────────────────────────────────────────────


def test_parse_next_link_returns_url_when_present():
    header = f'<{_BASE}/repos/owner/repo/releases?page=2>; rel="next", <{_BASE}/repos/owner/repo/releases?page=5>; rel="last"'
    assert _parse_next_link(header) == f"{_BASE}/repos/owner/repo/releases?page=2"


def test_parse_next_link_returns_none_when_absent():
    header = f'<{_BASE}/repos/owner/repo/releases?page=1>; rel="prev"'
    assert _parse_next_link(header) is None


def test_parse_next_link_returns_none_for_empty_header():
    assert _parse_next_link("") is None


# ── fetch_releases ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_releases_no_since(mock_api):
    releases = [
        {"tag_name": "v1.0", "published_at": "2026-01-15T00:00:00Z"},
        {"tag_name": "v0.9", "published_at": "2025-12-01T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
        200, json=releases
    )

    result = await github_client.fetch_releases(REPO, since=None)
    assert result == releases


@pytest.mark.asyncio
async def test_fetch_releases_with_since(mock_api):
    releases = [
        {"tag_name": "v2.0", "published_at": "2026-02-10T00:00:00Z"},
        {"tag_name": "v1.0", "published_at": "2026-01-05T00:00:00Z"},
        {"tag_name": "v0.9", "published_at": "2025-11-01T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
        200, json=releases
    )

    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = await github_client.fetch_releases(REPO, since=since)
    assert len(result) == 2
    assert result[0]["tag_name"] == "v2.0"
    assert result[1]["tag_name"] == "v1.0"


@pytest.mark.asyncio
async def test_fetch_releases_boundary_equal_since_is_included(mock_api):
    releases = [
        {"tag_name": "v1.0", "published_at": "2026-01-01T00:00:00Z"},
        {"tag_name": "v0.9", "published_at": "2025-12-01T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
        200, json=releases
    )

    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = await github_client.fetch_releases(REPO, since=since)
    assert len(result) == 1
    assert result[0]["tag_name"] == "v1.0"


@pytest.mark.asyncio
async def test_fetch_releases_skips_null_published_at(mock_api):
    releases = [
        {"tag_name": "draft", "published_at": None},
        {"tag_name": "v1.0", "published_at": "2026-02-01T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
        200, json=releases
    )

    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = await github_client.fetch_releases(REPO, since=since)
    assert len(result) == 1
    assert result[0]["tag_name"] == "v1.0"


@pytest.mark.asyncio
async def test_fetch_releases_empty_first_page(mock_api):
    mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
        200, json=[]
    )

    result = await github_client.fetch_releases(REPO, since=None)
    assert result == []


@pytest.mark.asyncio
async def test_fetch_releases_follows_pagination(mock_api):
    page1 = [{"tag_name": "v2.0", "published_at": "2026-02-10T00:00:00Z"}]
    page2 = [{"tag_name": "v1.0", "published_at": "2026-01-05T00:00:00Z"}]
    page2_url = f"{_BASE}/repos/{REPO}/releases?page=2&per_page=100"

    responses = iter(
        [
            httpx.Response(
                200, json=page1, headers={"link": f'<{page2_url}>; rel="next"'}
            ),
            httpx.Response(200, json=page2),
        ]
    )
    mock_api.get(f"/repos/{REPO}/releases").mock(side_effect=lambda _r: next(responses))

    result = await github_client.fetch_releases(REPO, since=None)
    assert [r["tag_name"] for r in result] == ["v2.0", "v1.0"]


@pytest.mark.asyncio
async def test_fetch_releases_stops_at_page_cap(mock_api, monkeypatch):
    """Pagination halts after MAX_PAGES even if more pages are available."""
    monkeypatch.setattr(github_client, "MAX_PAGES", 2)

    def _always_has_next(request):
        page = request.url.params.get("page", "1")
        next_page = int(page) + 1
        next_url = f"{_BASE}/repos/{REPO}/releases?page={next_page}&per_page=100"
        return httpx.Response(
            200,
            json=[
                {"tag_name": f"v{next_page}.0", "published_at": "2026-03-01T00:00:00Z"}
            ],
            headers={"link": f'<{next_url}>; rel="next"'},
        )

    mock_api.get(f"/repos/{REPO}/releases").mock(side_effect=_always_has_next)

    result = await github_client.fetch_releases(REPO, since=None)
    # Only MAX_PAGES=2 pages fetched
    assert len(result) == 2


# ── fetch_merged_prs ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_merged_prs_no_since(mock_api):
    pulls = [
        {"number": 10, "merged_at": "2026-02-01T00:00:00Z"},
        {"number": 9, "merged_at": None},  # closed but not merged
        {"number": 8, "merged_at": "2025-12-15T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(200, json=pulls)

    result = await github_client.fetch_merged_prs(REPO, since=None)
    assert len(result) == 2
    assert [pr["number"] for pr in result] == [10, 8]


@pytest.mark.asyncio
async def test_fetch_merged_prs_with_since(mock_api):
    pulls = [
        {"number": 10, "merged_at": "2026-02-01T00:00:00Z"},
        {"number": 9, "merged_at": "2026-01-15T00:00:00Z"},
        {"number": 8, "merged_at": "2025-12-01T00:00:00Z"},
        {"number": 7, "merged_at": None},
    ]
    mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(200, json=pulls)

    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = await github_client.fetch_merged_prs(REPO, since=since)
    assert len(result) == 2
    assert [pr["number"] for pr in result] == [10, 9]


@pytest.mark.asyncio
async def test_fetch_merged_prs_boundary_equal_since_is_included(mock_api):
    pulls = [
        {"number": 10, "merged_at": "2026-01-01T00:00:00Z"},
        {"number": 9, "merged_at": "2025-12-31T00:00:00Z"},
    ]
    mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(200, json=pulls)

    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = await github_client.fetch_merged_prs(REPO, since=since)
    assert len(result) == 1
    assert result[0]["number"] == 10


@pytest.mark.asyncio
async def test_fetch_merged_prs_empty_first_page(mock_api):
    mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(200, json=[])

    result = await github_client.fetch_merged_prs(REPO, since=None)
    assert result == []


@pytest.mark.asyncio
async def test_fetch_merged_prs_follows_pagination(mock_api):
    page1 = [{"number": 20, "merged_at": "2026-02-20T00:00:00Z"}]
    page2 = [{"number": 10, "merged_at": "2026-01-10T00:00:00Z"}]
    page2_url = f"{_BASE}/repos/{REPO}/pulls?page=2&per_page=100"

    responses = iter(
        [
            httpx.Response(
                200, json=page1, headers={"link": f'<{page2_url}>; rel="next"'}
            ),
            httpx.Response(200, json=page2),
        ]
    )
    mock_api.get(f"/repos/{REPO}/pulls").mock(side_effect=lambda _r: next(responses))

    result = await github_client.fetch_merged_prs(REPO, since=None)
    assert [pr["number"] for pr in result] == [20, 10]


@pytest.mark.asyncio
async def test_fetch_merged_prs_stops_early_when_all_older_than_since(mock_api):
    """Pagination stops when every PR on a page predates *since*."""
    since = datetime(2026, 2, 1, tzinfo=timezone.utc)

    page1 = [{"number": 20, "merged_at": "2026-02-15T00:00:00Z"}]
    page2 = [
        {"number": 9, "merged_at": "2025-12-01T00:00:00Z"},
        {"number": 8, "merged_at": "2025-11-01T00:00:00Z"},
    ]
    page2_url = f"{_BASE}/repos/{REPO}/pulls?page=2&per_page=100"

    call_count = 0

    def handler(request):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                200, json=page1, headers={"link": f'<{page2_url}>; rel="next"'}
            )
        if call_count == 2:
            # page3 would exist but must never be fetched after early stop
            return httpx.Response(
                200,
                json=page2,
                headers={"link": f'<{_BASE}/repos/{REPO}/pulls?page=3>; rel="next"'},
            )
        pytest.fail("page 3 was unexpectedly fetched")

    mock_api.get(f"/repos/{REPO}/pulls").mock(side_effect=handler)

    result = await github_client.fetch_merged_prs(REPO, since=since)
    # Only PR #20 passes the since filter; page3 was never requested
    assert [pr["number"] for pr in result] == [20]
    assert call_count == 2


# ── HTTP error propagation ──────────────────────────────────────


class TestHttpErrorHandling:
    @pytest.mark.asyncio
    async def test_fetch_releases_raises_on_http_error(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(500)

        with pytest.raises(httpx.HTTPStatusError):
            await github_client.fetch_releases(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_releases_returns_empty_on_404(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
            404, json={"message": "Not Found"}
        )

        result = await github_client.fetch_releases(REPO, since=None)
        assert result == []

    @pytest.mark.asyncio
    async def test_fetch_releases_raises_on_rate_limit(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
            429, headers={"x-ratelimit-reset": "1700000000"}
        )

        with pytest.raises(RateLimitError, match="rate limit exceeded"):
            await github_client.fetch_releases(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_releases_raises_on_403_rate_limit(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(
            403, text="You have exceeded a secondary rate limit"
        )

        with pytest.raises(RateLimitError, match="rate limit exceeded"):
            await github_client.fetch_releases(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_releases_raises_on_401(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).respond(401)

        with pytest.raises(AuthError, match="401"):
            await github_client.fetch_releases(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_releases_raises_on_timeout(self, mock_api):
        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).mock(
            side_effect=httpx.ReadTimeout("timed out")
        )

        with pytest.raises(TimeoutError, match="timed out"):
            await github_client.fetch_releases(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_merged_prs_raises_on_http_error(self, mock_api):
        mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(403)

        with pytest.raises(httpx.HTTPStatusError):
            await github_client.fetch_merged_prs(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_merged_prs_raises_on_rate_limit(self, mock_api):
        mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(
            429, headers={"x-ratelimit-reset": "1700000000"}
        )

        with pytest.raises(RateLimitError, match="rate limit exceeded"):
            await github_client.fetch_merged_prs(REPO, since=None)

    @pytest.mark.asyncio
    async def test_fetch_merged_prs_raises_on_401(self, mock_api):
        mock_api.get(f"/repos/{REPO}/pulls", params=_PULLS_PARAMS).respond(401)

        with pytest.raises(AuthError, match="401"):
            await github_client.fetch_merged_prs(REPO, since=None)


# ── Redirect handling ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_client_follows_redirects(mock_api):
    """Client follows a 301 redirect and returns the final 200 response body."""
    releases = [{"tag_name": "v1.0", "published_at": "2026-01-15T00:00:00Z"}]
    mock_api.get("/repos/old-owner/old-repo/releases").respond(
        301, headers={"Location": f"{_BASE}/repos/new-owner/new-repo/releases"}
    )
    mock_api.get("/repos/new-owner/new-repo/releases").respond(200, json=releases)

    result = await github_client.fetch_releases("old-owner/old-repo", since=None)
    assert result == releases


# ── Auth header ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_accept_header_set():
    assert github_client.client.headers["accept"] == "application/vnd.github+json"


class TestAuthHeaders:
    def test_auth_headers_returns_bearer_when_token_set_at_runtime(self, monkeypatch):
        """Token set in os.environ after import is picked up by _auth_headers()."""
        monkeypatch.setenv("GITHUB_TOKEN", "runtime-token")
        assert _auth_headers() == {"Authorization": "Bearer runtime-token"}

    def test_auth_headers_returns_empty_dict_when_token_absent(self, monkeypatch):
        """When GITHUB_TOKEN is absent, _auth_headers() returns {} and no auth is sent."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        assert _auth_headers() == {}

    @pytest.mark.asyncio
    async def test_paginate_sends_auth_header_when_token_set_at_runtime(
        self, monkeypatch, mock_api
    ):
        """Requests via _paginate() carry Authorization after env var set post-import."""
        monkeypatch.setenv("GITHUB_TOKEN", "late-bound-token")
        releases = [{"tag_name": "v1.0", "published_at": "2026-01-15T00:00:00Z"}]
        captured: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json=releases)

        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).mock(
            side_effect=_handler
        )

        await github_client.fetch_releases(REPO, since=None)

        assert len(captured) == 1
        assert captured[0].headers.get("authorization") == "Bearer late-bound-token"

    @pytest.mark.asyncio
    async def test_paginate_omits_auth_header_when_token_absent(
        self, monkeypatch, mock_api
    ):
        """When GITHUB_TOKEN is absent, no Authorization header is sent."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        releases = [{"tag_name": "v1.0", "published_at": "2026-01-15T00:00:00Z"}]
        captured: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json=releases)

        mock_api.get(f"/repos/{REPO}/releases", params=_RELEASES_PARAMS).mock(
            side_effect=_handler
        )

        await github_client.fetch_releases(REPO, since=None)

        assert len(captured) == 1
        assert "authorization" not in captured[0].headers


# ── fetch_rate_limit ────────────────────────────────────────────


class TestFetchRateLimit:
    @pytest.mark.asyncio
    async def test_fetch_rate_limit_returns_rate_object(self, mock_api):
        payload = {
            "resources": {
                "core": {
                    "limit": 5000,
                    "remaining": 4823,
                    "reset": 1741234567,
                    "used": 177,
                }
            },
            "rate": {
                "limit": 5000,
                "remaining": 4823,
                "reset": 1741234567,
                "used": 177,
            },
        }
        mock_api.get("/rate_limit").respond(200, json=payload)

        result = await fetch_rate_limit()

        assert result == {
            "limit": 5000,
            "remaining": 4823,
            "reset": 1741234567,
            "used": 177,
        }

    @pytest.mark.asyncio
    async def test_fetch_rate_limit_returns_empty_on_non_200(self, mock_api):
        mock_api.get("/rate_limit").respond(401)

        result = await fetch_rate_limit()

        assert result == {}

    @pytest.mark.asyncio
    async def test_fetch_rate_limit_returns_empty_on_network_error(self, mock_api):
        mock_api.get("/rate_limit").mock(
            side_effect=httpx.ConnectError("connection refused")
        )

        result = await fetch_rate_limit()

        assert result == {}

    @pytest.mark.asyncio
    async def test_fetch_rate_limit_returns_empty_when_rate_key_missing(self, mock_api):
        mock_api.get("/rate_limit").respond(200, json={"resources": {}})

        result = await fetch_rate_limit()

        assert result == {}

    @pytest.mark.asyncio
    async def test_fetch_rate_limit_sends_auth_header(self, mock_api):
        payload = {
            "rate": {"limit": 5000, "remaining": 4999, "reset": 9999999999, "used": 1}
        }
        captured: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json=payload)

        mock_api.get("/rate_limit").mock(side_effect=_handler)

        result = await fetch_rate_limit(token="ghp_test123")

        assert len(captured) == 1
        assert captured[0].headers.get("authorization") == "Bearer ghp_test123"
        assert result["remaining"] == 4999

    @pytest.mark.asyncio
    async def test_fetch_rate_limit_no_token_omits_auth_header(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        payload = {
            "rate": {"limit": 60, "remaining": 60, "reset": 9999999999, "used": 0}
        }
        captured_headers: list[dict] = []

        async def _fake_get(url, headers=None, **kwargs):
            captured_headers.append(dict(headers) if headers else {})
            return httpx.Response(200, json=payload)

        with patch.object(github_client.client, "get", side_effect=_fake_get):
            result = await fetch_rate_limit(token=None)

        assert len(captured_headers) == 1
        assert "Authorization" not in captured_headers[0]
        assert result["limit"] == 60
