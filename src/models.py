from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_serializer


class WatchlistSource(str, Enum):
    """Source that caused a repository to be added to the watchlist."""

    manual = "manual"
    curated = "curated"
    dependency_scan = "dependency_scan"


class SourceType(str, Enum):
    """The kind of GitHub event that produced a change entry."""

    release = "release"
    pull_request = "pull_request"


class Category(str, Enum):
    """Semantic category assigned to a change entry."""

    feature = "feature"
    bugfix = "bugfix"
    breaking_change = "breaking_change"
    deprecation = "deprecation"
    other = "other"


class Priority(str, Enum):
    """Actionable priority bucket for a change entry."""

    urgent = "Urgent"
    act = "Act"
    review = "Review"
    ignore = "Ignore"


class Confidence(str, Enum):
    """Confidence level of an extracted summary."""

    high = "high"
    medium = "medium"
    low = "low"


class DecisionFrame(BaseModel):
    """Enriched change model — the data contract for display/action layers."""

    id: str
    repo: str
    title: str
    category: Category
    priority: Priority
    tldr: str
    actions: list[str]
    confidence: Confidence
    classification_basis: str | None = None
    tldr_method: str  # "llm" | "heuristic"
    tldr_fallback_reason: str | None = (
        None  # "no_model" | "timeout" | "budget" | "error" | None
    )
    url: str
    timestamp: datetime
    source_type: SourceType
    author: str | None = None
    resources: list[str] = Field(default_factory=list)


class WatchlistEntry(BaseModel):
    """A repository being tracked for changes.

    Attributes:
        repo: Repository in owner/name format.
        alias: Optional human-readable label for the repository.
        source: How the repository was added to the watchlist.
        added_at: UTC datetime when the repository was added.
        last_synced_at: UTC datetime of the most recent successful sync, or None if never synced.
        last_sync_error: String representation of the last sync failure, or None if no error.
        last_sync_error_at: UTC datetime of the last sync failure, or None if no error.
    """

    repo: str = Field(
        ..., pattern=r"^[^/]+/[^/]+$", description="Repository in owner/name format"
    )
    alias: Optional[str] = None
    source: WatchlistSource
    added_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_synced_at: Optional[datetime] = None
    last_sync_error: Optional[str] = None
    last_sync_error_at: Optional[datetime] = None


class ChangeEntry(BaseModel):
    """A single tracked change from a GitHub repository.

    Attributes:
        id: Unique identifier for this change entry (UUID).
        repo: Repository in owner/name format that produced the change.
        source_type: Whether the change came from a release or a pull request.
        title: Human-readable title of the change.
        description: Optional extended description (e.g. release body).
        category: Semantic category of the change.
        author: GitHub login of the user who authored the change.
        timestamp: Timezone-aware UTC datetime when the change occurred.
        url: URL to the GitHub release or pull request.
        metadata: Arbitrary key/value pairs with extra context (e.g. PR number, tag name).
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    repo: str
    source_type: SourceType
    title: str
    description: Optional[str] = None
    category: Category
    author: str
    timestamp: datetime
    url: str
    metadata: dict[str, str] = Field(default_factory=dict)


class ChangeSummary(BaseModel):
    """A slim projection of a ChangeEntry for display-optimised consumers.

    Attributes:
        repo: Repository in owner/name format.
        category: Semantic category of the change.
        source_type: Whether the change came from a release or a pull request.
        title: Human-readable title of the change.
        summary: First meaningful line extracted from description, or None.
        timestamp: Timezone-aware UTC datetime when the change occurred.
        url: URL to the GitHub release or pull request.
    """

    repo: str
    category: Category
    source_type: SourceType
    title: str
    summary: Optional[str] = None
    timestamp: datetime
    url: str


class SyncError(BaseModel):
    """Describes a per-repo sync failure."""

    repo: str
    error: str


class SyncResult(BaseModel):
    """Result returned by the sync endpoint."""

    synced: int
    errors: list[SyncError] = Field(default_factory=list)

    @model_serializer
    def _serialize(self) -> dict:
        result: dict = {"synced": self.synced}
        if self.errors:
            result["errors"] = [e.model_dump() for e in self.errors]
        return result


class AddWatchlistRequest(BaseModel):
    """Request body for adding a repository to the watchlist.

    Attributes:
        repo: Repository in owner/name format.
        alias: Optional human-readable label for the repository.
    """

    repo: str = Field(
        ..., pattern=r"^[^/]+/[^/]+$", description="Repository in owner/name format"
    )
    alias: Optional[str] = None
