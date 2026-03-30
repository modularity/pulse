"""Enrichment pipeline: assemble DecisionFrame from raw ChangeEntry."""

from __future__ import annotations

import asyncio
import logging

from src.actions.rules import recommend_actions
from src.models import ChangeEntry, Confidence, DecisionFrame, Priority
from src.priority import assign_priority
from src.resources import discover_resources
from src.summarize import extract_tldr

logger = logging.getLogger(__name__)


async def enrich(entry: ChangeEntry, model: str | None = None) -> DecisionFrame:
    """Build a DecisionFrame from a ChangeEntry. Never raises."""
    try:
        priority = assign_priority(entry)
        actions = recommend_actions(entry.category, priority)

        if model is not None:
            try:
                tldr, confidence = await extract_tldr(
                    entry.description, model, entry.title
                )
                tldr_method = "llm"
                tldr_fallback_reason = None
            except Exception:
                logger.warning(
                    "extract_tldr raised for entry %s; falling back to heuristic",
                    entry.id,
                    exc_info=True,
                )
                tldr = entry.title[:120] or "No summary available"
                confidence = Confidence.low
                tldr_method = "heuristic"
                tldr_fallback_reason = "error"
        else:
            tldr, confidence = await extract_tldr(entry.description, None, entry.title)
            tldr_method = "heuristic"
            tldr_fallback_reason = "no_model"

        try:
            found_resources = await discover_resources(entry)
            resource_urls = [r.url for r in found_resources]
        except Exception:
            resource_urls = []

        return DecisionFrame(
            id=entry.id,
            repo=entry.repo,
            title=entry.title,
            category=entry.category,
            priority=priority,
            tldr=tldr,
            actions=actions,
            confidence=confidence,
            classification_basis=None,
            tldr_method=tldr_method,
            tldr_fallback_reason=tldr_fallback_reason,
            url=entry.url,
            timestamp=entry.timestamp,
            source_type=entry.source_type,
            author=entry.author,
            resources=resource_urls,
        )
    except Exception:
        logger.exception("enrich() failed unexpectedly for entry %s", entry.id)
        return DecisionFrame(
            id=entry.id,
            repo=entry.repo,
            title=entry.title,
            category=entry.category,
            priority=Priority.ignore,
            tldr=entry.title[:120] or "No summary available",
            actions=[],
            confidence=Confidence.low,
            classification_basis=None,
            tldr_method="heuristic",
            tldr_fallback_reason="error",
            url=entry.url,
            timestamp=entry.timestamp,
            source_type=entry.source_type,
            author=entry.author,
        )


async def enrich_all(
    entries: list[ChangeEntry],
    model: str | None = None,
    limit_llm: int = 20,
) -> list[DecisionFrame]:
    """Enrich a list of ChangeEntries in parallel async batch.

    LLM calls capped at limit_llm per invocation.
    Entries beyond the cap use the heuristic path only.
    """
    tasks = [
        enrich(entry, model if i < limit_llm else None)
        for i, entry in enumerate(entries)
    ]
    return list(await asyncio.gather(*tasks))
