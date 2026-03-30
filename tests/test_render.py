"""Tests for src/render.py — render_pulse() and render_error()."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.models import (
    Category,
    Confidence,
    DecisionFrame,
    Priority,
    SourceType,
)
from src.render import (
    PulseMeta,
    PulseOptions,
    _format_relative_time,
    _render_frame_lines,
    render_error,
    render_pulse,
)


def _make_frame(**kwargs) -> DecisionFrame:
    defaults = dict(
        id=str(uuid.uuid4()),
        repo="owner/repo",
        title="Test title",
        category=Category.feature,
        priority=Priority.review,
        tldr="Test TLDR",
        actions=[],
        confidence=Confidence.high,
        tldr_method="heuristic",
        url="https://github.com/owner/repo/pull/1",
        timestamp=datetime.now(timezone.utc),
        source_type=SourceType.pull_request,
    )
    defaults.update(kwargs)
    return DecisionFrame(**defaults)


def _make_meta(**kwargs) -> PulseMeta:
    defaults = dict(
        total_changes=1,
        synced_repos=1,
        oldest_timestamp=datetime.now(timezone.utc),
        newest_timestamp=datetime.now(timezone.utc),
        truncated=False,
    )
    defaults.update(kwargs)
    return PulseMeta(**defaults)


class TestRenderPulse:
    def test_ignore_frames_not_shown(self):
        frame = _make_frame(priority=Priority.ignore, title="Should be hidden")
        result = render_pulse([frame], PulseOptions(), _make_meta())
        assert "Should be hidden" not in result

    def test_urgent_capped_at_limit(self):
        frames = [
            _make_frame(priority=Priority.urgent, title=f"Urgent #{i}")
            for i in range(30)
        ]
        result = render_pulse(
            frames, PulseOptions(limit=20), _make_meta(total_changes=30)
        )
        assert "(and 10 more in Urgent)" in result
        # First 20 are shown, items 20-29 are not
        assert "Urgent #0" in result
        assert "Urgent #19" in result
        assert "Urgent #20" not in result

    def test_act_capped_at_limit(self):
        frames = [
            _make_frame(priority=Priority.act, title=f"Act #{i}") for i in range(10)
        ]
        result = render_pulse(
            frames, PulseOptions(limit=5), _make_meta(total_changes=10)
        )
        assert "(and 5 more in Act)" in result

    def test_review_capped_at_limit(self):
        frames = [
            _make_frame(priority=Priority.review, title=f"Review #{i}")
            for i in range(10)
        ]
        result = render_pulse(
            frames, PulseOptions(limit=5), _make_meta(total_changes=10)
        )
        assert "(and 5 more in Review)" in result

    def test_plain_no_ansi(self):
        frame = _make_frame(priority=Priority.review)
        result = render_pulse([frame], PulseOptions(plain=True), _make_meta())
        assert "\x1b[" not in result

    def test_json_out_is_valid_json(self):
        frame = _make_frame(priority=Priority.review)
        result = render_pulse([frame], PulseOptions(json_out=True), _make_meta())
        data = json.loads(result)
        assert "frames" in data
        assert "meta" in data

    def test_low_confidence_prefixed_with_tilde(self):
        frame = _make_frame(confidence=Confidence.low, priority=Priority.review)
        result = render_pulse([frame], PulseOptions(plain=True), _make_meta())
        assert "~ " in result

    def test_title_truncated_at_80(self):
        long_title = "x" * 90
        frame = _make_frame(
            title=long_title, priority=Priority.review, confidence=Confidence.high
        )
        result = render_pulse([frame], PulseOptions(plain=True), _make_meta())
        assert "\u2026" in result
        # Title portion of the rendered line (after stripping "[CATEGORY] " prefix)
        # must be at most 83 chars (80-char title + possible "~ " prefix)
        for line in result.splitlines():
            if "x" in line:
                title_part = re.sub(r"^(~ )?\[[A-Z_]+\] ", "", line)
                assert len(title_part) <= 83

    def test_footer_shows_counts(self):
        frame = _make_frame(priority=Priority.review)
        meta = _make_meta(total_changes=42, synced_repos=7)
        result = render_pulse([frame], PulseOptions(plain=True), meta)
        assert "42 changes" in result
        assert "7 repos" in result

    def test_line_count_under_hard_cap(self):
        frames = (
            [_make_frame(priority=Priority.urgent) for _ in range(70)]
            + [_make_frame(priority=Priority.act) for _ in range(70)]
            + [_make_frame(priority=Priority.review) for _ in range(60)]
        )
        result = render_pulse(frames, PulseOptions(), _make_meta(total_changes=200))
        assert len(result.splitlines()) <= 120


class TestRenderFrameLines:
    def test_render_frame_lines_includes_tldr(self):
        frame = _make_frame(
            tldr="Security fix for CVE-2025-1234", priority=Priority.review
        )
        lines = _render_frame_lines(frame, plain=True)
        assert len(lines) == 3
        assert any("↳ Security fix for CVE-2025-1234" in line for line in lines)

    def test_render_frame_lines_empty_tldr_no_extra_line(self):
        frame = _make_frame(tldr="", priority=Priority.review)
        lines = _render_frame_lines(frame, plain=True)
        assert len(lines) == 2

    def test_tldr_with_arrow_cp1252_does_not_raise(self):
        """TL;DR containing → (U+2192) must not raise on cp1252 encoding."""
        frame = _make_frame(tldr="Ctrl+X \u2192 /", priority=Priority.review)
        lines = _render_frame_lines(frame, plain=True, encoding="cp1252")
        assert len(lines) == 3
        tldr_line = lines[2]
        assert "?" in tldr_line
        assert "\u2192" not in tldr_line
        assert "Ctrl+X" in tldr_line
        assert "/" in tldr_line

    def test_title_with_non_cp1252_char_is_sanitized(self):
        """Title containing a non-cp1252 character is replaced with '?' when encoding=cp1252."""
        frame = _make_frame(title="Fix: A\u2192B bug", priority=Priority.review)
        lines = _render_frame_lines(frame, plain=True, encoding="cp1252")
        title_line = lines[0]
        assert "?" in title_line
        assert "\u2192" not in title_line
        assert "Fix: A" in title_line
        assert "B bug" in title_line


class TestRenderError:
    def test_render_error_no_store(self):
        result = render_error("no_store")
        assert len(result) > 0

    @pytest.mark.parametrize(
        "code",
        [
            "no_store",
            "no_repos",
            "no_changes",
            "sync_required",
            "rate_limited",
            "llm_unavailable",
        ],
    )
    def test_render_error_all_codes_non_empty(self, code: str):
        result = render_error(code)
        assert isinstance(result, str)
        assert len(result) > 0

    def test_render_error_with_detail_includes_detail(self):
        result = render_error("no_store", detail="extra context")
        assert "extra context" in result
        assert "\u2014" in result


class TestFormatRelativeTime:
    def test_none_returns_never(self):
        assert _format_relative_time(None) == "never"

    def test_minutes_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(minutes=5)
        result = _format_relative_time(dt)
        assert result.endswith("m ago")

    def test_hours_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(hours=3)
        result = _format_relative_time(dt)
        assert result.endswith("h ago")

    def test_days_ago(self):
        dt = datetime.now(timezone.utc) - timedelta(days=2)
        result = _format_relative_time(dt)
        assert result.endswith("d ago")
