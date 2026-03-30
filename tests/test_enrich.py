"""Tests for src/enrich.py — enrich() and enrich_all()."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from src.enrich import enrich, enrich_all
from src.models import Category, ChangeEntry, Confidence, Priority, SourceType


def _make_entry(**kwargs) -> ChangeEntry:
    defaults = dict(
        repo="owner/repo",
        source_type=SourceType.release,
        title="Some title",
        description="Some description for testing purposes.",
        category=Category.feature,
        author="author",
        timestamp=datetime.now(timezone.utc),
        url="https://github.com/owner/repo/releases/tag/v1.0",
    )
    defaults.update(kwargs)
    return ChangeEntry(**defaults)


class TestEnrich:
    @pytest.mark.asyncio
    async def test_enrich_url_always_present(self):
        entry = _make_entry(url="https://github.com/owner/repo/releases/tag/v1.0")
        frame = await enrich(entry)
        assert frame.url == entry.url

    @pytest.mark.asyncio
    async def test_enrich_priority_is_priority_instance(self):
        entry = _make_entry()
        frame = await enrich(entry)
        assert isinstance(frame.priority, Priority)

    @pytest.mark.asyncio
    async def test_enrich_confidence_low_on_llm_error(self):
        entry = _make_entry()
        with patch("src.enrich.extract_tldr", side_effect=RuntimeError("LLM error")):
            frame = await enrich(entry, model="ollama/llama3")
        assert frame.confidence == Confidence.low
        assert frame.tldr_method == "heuristic"
        assert frame.tldr_fallback_reason == "error"

    @pytest.mark.asyncio
    async def test_enrich_ignore_has_no_actions(self):
        entry = _make_entry(category=Category.other)
        frame = await enrich(entry)
        assert frame.actions == []

    @pytest.mark.asyncio
    async def test_enrich_never_raises_on_bad_input(self):
        entry = _make_entry(title="", description="")
        frame = await enrich(entry)
        assert frame is not None

    @pytest.mark.asyncio
    async def test_enrich_all_respects_limit_llm(self):
        entries = [_make_entry() for _ in range(5)]
        call_count = 0

        async def mock_extract_tldr(description, model=None, title=""):
            nonlocal call_count
            if model is not None:
                call_count += 1
            return ("summary", Confidence.low)

        with patch("src.enrich.extract_tldr", side_effect=mock_extract_tldr):
            await enrich_all(entries, model="ollama/llama3", limit_llm=2)

        assert call_count <= 2

    @pytest.mark.asyncio
    async def test_enrich_discover_resources_exception_yields_empty_resources(self):
        entry = _make_entry()
        with patch(
            "src.enrich.discover_resources", side_effect=RuntimeError("network error")
        ):
            frame = await enrich(entry)
        assert frame.resources == []

    @pytest.mark.asyncio
    async def test_enrich_outer_exception_returns_fallback_frame(self):
        entry = _make_entry()
        with patch(
            "src.enrich.assign_priority", side_effect=RuntimeError("unexpected")
        ):
            frame = await enrich(entry)
        assert frame.priority == Priority.ignore
        assert frame.confidence == Confidence.low
        assert frame.tldr_fallback_reason == "error"
