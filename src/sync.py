from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from src.category import categorize
from src.github_client import fetch_merged_prs, fetch_releases
from src.models import ChangeEntry, SourceType
from src.store import FeedStore


def _parse_ts(raw: str) -> datetime:
    """Parse a GitHub ISO-8601 timestamp, handling the trailing 'Z'."""
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


async def sync_repo(
    repo: str,
    since: datetime | None,
    store: FeedStore,
) -> int:
    """Fetch and store new releases and merged PRs for a single repository.

    Fetches releases and merged pull requests from GitHub concurrently, converts
    them to ``ChangeEntry`` objects, and adds them to the store.

    Args:
        repo: Repository in owner/name format.
        since: If provided, only fetch changes that occurred after this datetime.
        store: The feed store where new change entries will be saved.

    Returns:
        The number of new change entries that were added to the store.
    """
    releases, prs = await asyncio.gather(
        fetch_releases(repo, since),
        fetch_merged_prs(repo, since),
    )

    entries: list[ChangeEntry] = []

    for pr in prs:
        merged_at = pr.get("merged_at")
        if not merged_at:
            continue
        timestamp = _parse_ts(merged_at)
        if since is not None and timestamp <= since:
            continue
        label_names = [lbl["name"] for lbl in pr.get("labels", [])]
        title = pr.get("title", "")
        pr_body = pr.get("body")
        entries.append(
            ChangeEntry(
                id=f"{repo}:pr:{pr['number']}",
                repo=repo,
                source_type=SourceType.pull_request,
                title=title,
                description=pr_body,
                category=categorize(label_names, title, description=pr_body),
                author=pr["user"]["login"],
                timestamp=timestamp,
                url=pr["html_url"],
                metadata={
                    "pr_number": str(pr["number"]),
                    "labels": json.dumps(label_names),
                },
            )
        )

    for release in releases:
        published_at = release.get("published_at")
        if not published_at:
            continue
        timestamp = _parse_ts(published_at)
        if since is not None and timestamp <= since:
            continue
        title = release.get("name") or release.get("tag_name", "")
        author_obj = release.get("author") or {}
        release_body = release.get("body")
        entries.append(
            ChangeEntry(
                id=f"{repo}:release:{release['tag_name']}",
                repo=repo,
                source_type=SourceType.release,
                title=title,
                description=release_body,
                category=categorize([], title, description=release_body),
                author=author_obj.get("login", ""),
                timestamp=timestamp,
                url=release["html_url"],
                metadata={"tag_name": release["tag_name"]},
            )
        )

    added = store.add_changes(entries)
    store.update_last_synced_at(repo, datetime.now(timezone.utc))
    return len(added)
