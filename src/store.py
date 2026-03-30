from __future__ import annotations

import json
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.models import Category, ChangeEntry, SourceType, WatchlistEntry


class MemoryStore:
    """In-memory store for the watchlist and change feed.

    Holds all tracked repositories and their associated change entries for the
    lifetime of the process. Data is not persisted across restarts.
    """

    def __init__(self) -> None:
        """Initialise an empty store with no repositories or changes."""
        self._watchlist: dict[str, WatchlistEntry] = {}
        self._changes: list[ChangeEntry] = []
        self._change_ids: set[str] = set()

    def get_last_pulse_at(self) -> datetime | None:
        """Return None — MemoryStore does not persist pulse timestamps."""
        return None

    def set_last_pulse_at(self, dt: datetime) -> None:
        """No-op — MemoryStore does not persist pulse timestamps."""

    # --- Watchlist ---

    def add_repo(self, entry: WatchlistEntry) -> WatchlistEntry:
        """Add or replace a repository in the watchlist.

        Args:
            entry: The watchlist entry to store.

        Returns:
            The entry that was stored.
        """
        self._watchlist[entry.repo] = entry
        return entry

    def remove_repo(self, repo: str) -> bool:
        """Remove a repository from the watchlist.

        Args:
            repo: Repository in owner/name format.

        Returns:
            True if the repository was found and removed, False otherwise.
        """
        return self._watchlist.pop(repo, None) is not None

    def list_repos(self) -> list[WatchlistEntry]:
        """Return all repositories currently in the watchlist.

        Returns:
            List of watchlist entries in insertion order.
        """
        return list(self._watchlist.values())

    def get_repo(self, repo: str) -> Optional[WatchlistEntry]:
        """Look up a single repository in the watchlist.

        Args:
            repo: Repository in owner/name format.

        Returns:
            The matching watchlist entry, or None if not found.
        """
        return self._watchlist.get(repo)

    def update_last_synced_at(self, repo: str, dt: datetime) -> None:
        """Update the last_synced_at timestamp for a watchlist entry.

        Also clears any previously recorded sync error fields.

        Args:
            repo: Repository in owner/name format.
            dt: The datetime to set as last_synced_at.
        """
        entry = self._watchlist.get(repo)
        if entry is not None:
            self._watchlist[repo] = entry.model_copy(
                update={
                    "last_synced_at": dt,
                    "last_sync_error": None,
                    "last_sync_error_at": None,
                }
            )

    def update_sync_error(self, repo: str, error: str, dt: datetime) -> None:
        """Record a sync failure message and timestamp for the given repo.

        Args:
            repo: Repository in owner/name format.
            error: String representation of the exception (truncated to 200 chars).
            dt: The UTC datetime when the failure occurred.
        """
        entry = self._watchlist.get(repo)
        if entry is not None:
            self._watchlist[repo] = entry.model_copy(
                update={
                    "last_sync_error": error[:200],
                    "last_sync_error_at": dt,
                }
            )

    # --- Changes ---

    def add_changes(self, entries: list[ChangeEntry]) -> list[ChangeEntry]:
        """Append change entries to the feed, skipping duplicates.

        Args:
            entries: Change entries to add.

        Returns:
            The subset of entries that were newly added (excluding duplicates).

        Raises:
            ValueError: If an entry references a repo not in the watchlist.
            ValueError: If an entry has a timezone-naive timestamp.
        """
        added = []
        for entry in entries:
            if entry.repo not in self._watchlist:
                raise ValueError(f"repo {entry.repo!r} is not in the watchlist")
            if entry.timestamp.tzinfo is None:
                raise ValueError(
                    f"change {entry.id!r} has a naive timestamp; use a timezone-aware datetime"
                )
            if entry.id not in self._change_ids:
                self._changes.append(entry)
                self._change_ids.add(entry.id)
                added.append(entry)
        return added

    def query_changes(
        self,
        repo: Optional[str] = None,
        source_type: Optional[SourceType] = None,
        category: Optional[Category] = None,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
    ) -> list[ChangeEntry]:
        """Query change entries with optional filters.

        All provided filters are applied with AND semantics. Results are
        returned sorted by timestamp descending (newest first).

        Args:
            repo: If provided, only return changes for this repository.
            source_type: If provided, filter by release or pull request.
            category: If provided, filter by semantic category.
            from_date: If provided, only return changes at or after this datetime.
            to_date: If provided, only return changes at or before this datetime.

        Returns:
            Filtered list of change entries sorted by timestamp descending.
        """
        results = self._changes

        if repo is not None:
            results = [c for c in results if c.repo == repo]
        if source_type is not None:
            results = [c for c in results if c.source_type == source_type]
        if category is not None:
            results = [c for c in results if c.category == category]
        if from_date is not None:
            results = [c for c in results if c.timestamp >= from_date]
        if to_date is not None:
            results = [c for c in results if c.timestamp <= to_date]

        return sorted(results, key=lambda c: c.timestamp, reverse=True)

    def get_change_by_id(self, entry_id: str) -> Optional[ChangeEntry]:
        """Look up a single change entry by its ID.

        Args:
            entry_id: The UUID string identifying the change entry.

        Returns:
            The matching change entry, or None if not found.
        """
        for entry in self._changes:
            if entry.id == entry_id:
                return entry
        return None

    def update_change_metadata(self, entry_id: str, key: str, value: str) -> bool:
        """Update a single metadata key on an existing change entry.

        Args:
            entry_id: The UUID string identifying the change entry.
            key: Metadata key to set.
            value: Value to assign to the key.

        Returns:
            True if the entry was found and updated, False otherwise.
        """
        for i, entry in enumerate(self._changes):
            if entry.id == entry_id:
                self._changes[i] = entry.model_copy(
                    update={"metadata": {**entry.metadata, key: value}}
                )
                return True
        return False


# Backward-compatible alias
FeedStore = MemoryStore

_DEFAULT_PATH = Path.home() / ".local" / "share" / "pulse" / "store.json"


class FileStore:
    """File-backed store for the watchlist and change feed.

    Persists data to a JSON file so that state survives process restarts.
    Writes are atomic: data is written to a temporary file then renamed into
    place to avoid partial JSON on disk.
    """

    def __init__(self, path: Path = _DEFAULT_PATH) -> None:
        """Initialise the store, loading existing data from *path* if present.

        Args:
            path: Path to the JSON store file. Parent directories are created
                automatically on the first write.
        """
        self._path = path
        self._watchlist: dict[str, WatchlistEntry] = {}
        self._changes: list[ChangeEntry] = []
        self._change_ids: set[str] = set()
        self._last_pulse_at: datetime | None = None
        self._load()

    # --- Persistence helpers ---

    def _load(self) -> None:
        """Load state from disk if the store file exists."""
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            bak_path = self._path.with_name(f"{self._path.name}.bak-{timestamp}")
            self._path.rename(bak_path)
            warnings.warn(
                f"Store file was malformed and could not be loaded. "
                f"The corrupt file has been backed up to {bak_path}. "
                f"Starting with an empty store.",
                UserWarning,
                stacklevel=2,
            )
            return
        for raw in data.get("watchlist", []):
            entry = WatchlistEntry.model_validate(raw)
            self._watchlist[entry.repo] = entry
        for raw in data.get("changes", []):
            entry = ChangeEntry.model_validate(raw)
            self._changes.append(entry)
            self._change_ids.add(entry.id)
        raw_lpa = data.get("last_pulse_at")
        if raw_lpa:
            loaded = datetime.fromisoformat(raw_lpa)
            if loaded.tzinfo is None:
                loaded = loaded.replace(tzinfo=timezone.utc)
            self._last_pulse_at = loaded

    def _save(self) -> None:
        """Atomically write the current state to disk."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "watchlist": [e.model_dump(mode="json") for e in self._watchlist.values()],
            "changes": [e.model_dump(mode="json") for e in self._changes],
            "last_pulse_at": self._last_pulse_at.isoformat()
            if self._last_pulse_at
            else None,
        }
        tmp_file = self._path.with_suffix(".tmp")
        tmp_file.write_text(json.dumps(payload), encoding="utf-8")
        tmp_file.replace(self._path)

    def get_last_pulse_at(self) -> datetime | None:
        """Return the UTC datetime of the most recent successful pulse run, or None."""
        return self._last_pulse_at

    def set_last_pulse_at(self, dt: datetime) -> None:
        """Record dt as the last pulse timestamp and persist to disk."""
        self._last_pulse_at = dt
        self._save()

    # --- Watchlist ---

    def add_repo(self, entry: WatchlistEntry) -> WatchlistEntry:
        """Add or replace a repository in the watchlist.

        Args:
            entry: The watchlist entry to store.

        Returns:
            The entry that was stored.
        """
        self._watchlist[entry.repo] = entry
        self._save()
        return entry

    def remove_repo(self, repo: str) -> bool:
        """Remove a repository from the watchlist.

        Args:
            repo: Repository in owner/name format.

        Returns:
            True if the repository was found and removed, False otherwise.
        """
        removed = self._watchlist.pop(repo, None) is not None
        if removed:
            self._save()
        return removed

    def list_repos(self) -> list[WatchlistEntry]:
        """Return all repositories currently in the watchlist.

        Returns:
            List of watchlist entries in insertion order.
        """
        return list(self._watchlist.values())

    def get_repo(self, repo: str) -> Optional[WatchlistEntry]:
        """Look up a single repository in the watchlist.

        Args:
            repo: Repository in owner/name format.

        Returns:
            The matching watchlist entry, or None if not found.
        """
        return self._watchlist.get(repo)

    def update_last_synced_at(self, repo: str, dt: datetime) -> None:
        """Update the last_synced_at timestamp for a watchlist entry.

        Also clears any previously recorded sync error fields.

        Args:
            repo: Repository in owner/name format.
            dt: The datetime to set as last_synced_at.
        """
        entry = self._watchlist.get(repo)
        if entry is not None:
            self._watchlist[repo] = entry.model_copy(
                update={
                    "last_synced_at": dt,
                    "last_sync_error": None,
                    "last_sync_error_at": None,
                }
            )
            self._save()

    def update_sync_error(self, repo: str, error: str, dt: datetime) -> None:
        """Record a sync failure message and timestamp for the given repo.

        Args:
            repo: Repository in owner/name format.
            error: String representation of the exception (truncated to 200 chars).
            dt: The UTC datetime when the failure occurred.
        """
        entry = self._watchlist.get(repo)
        if entry is not None:
            self._watchlist[repo] = entry.model_copy(
                update={
                    "last_sync_error": error[:200],
                    "last_sync_error_at": dt,
                }
            )
            self._save()

    # --- Changes ---

    def add_changes(self, entries: list[ChangeEntry]) -> list[ChangeEntry]:
        """Append change entries to the feed, skipping duplicates.

        Args:
            entries: Change entries to add.

        Returns:
            The subset of entries that were newly added (excluding duplicates).

        Raises:
            ValueError: If an entry references a repo not in the watchlist.
            ValueError: If an entry has a timezone-naive timestamp.
        """
        added = []
        for entry in entries:
            if entry.repo not in self._watchlist:
                raise ValueError(f"repo {entry.repo!r} is not in the watchlist")
            if entry.timestamp.tzinfo is None:
                raise ValueError(
                    f"change {entry.id!r} has a naive timestamp; use a timezone-aware datetime"
                )
            if entry.id not in self._change_ids:
                self._changes.append(entry)
                self._change_ids.add(entry.id)
                added.append(entry)
        if added:
            self._save()
        return added

    def query_changes(
        self,
        repo: Optional[str] = None,
        source_type: Optional[SourceType] = None,
        category: Optional[Category] = None,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
    ) -> list[ChangeEntry]:
        """Query change entries with optional filters.

        All provided filters are applied with AND semantics. Results are
        returned sorted by timestamp descending (newest first).

        Args:
            repo: If provided, only return changes for this repository.
            source_type: If provided, filter by release or pull request.
            category: If provided, filter by semantic category.
            from_date: If provided, only return changes at or after this datetime.
            to_date: If provided, only return changes at or before this datetime.

        Returns:
            Filtered list of change entries sorted by timestamp descending.
        """
        results = self._changes

        if repo is not None:
            results = [c for c in results if c.repo == repo]
        if source_type is not None:
            results = [c for c in results if c.source_type == source_type]
        if category is not None:
            results = [c for c in results if c.category == category]
        if from_date is not None:
            results = [c for c in results if c.timestamp >= from_date]
        if to_date is not None:
            results = [c for c in results if c.timestamp <= to_date]

        return sorted(results, key=lambda c: c.timestamp, reverse=True)

    def get_change_by_id(self, entry_id: str) -> Optional[ChangeEntry]:
        """Look up a single change entry by its ID.

        Args:
            entry_id: The UUID string identifying the change entry.

        Returns:
            The matching change entry, or None if not found.
        """
        for entry in self._changes:
            if entry.id == entry_id:
                return entry
        return None

    def update_change_metadata(self, entry_id: str, key: str, value: str) -> bool:
        """Update a single metadata key on an existing change entry.

        Args:
            entry_id: The UUID string identifying the change entry.
            key: Metadata key to set.
            value: Value to assign to the key.

        Returns:
            True if the entry was found and updated, False otherwise.
        """
        for i, entry in enumerate(self._changes):
            if entry.id == entry_id:
                self._changes[i] = entry.model_copy(
                    update={"metadata": {**entry.metadata, key: value}}
                )
                self._save()
                return True
        return False

    def count_for_repo(self, repo: str) -> int:
        """Return the number of change entries in the store for the given repo.

        Args:
            repo: Repository in owner/name format.

        Returns:
            Count of ChangeEntry records whose repo field matches the argument.
        """
        return sum(1 for c in self._changes if c.repo == repo)
