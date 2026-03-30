from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from src.models import Confidence, DecisionFrame, Priority

_ANSI_BOLD = "\x1b[1m"
_ANSI_RED = "\x1b[31m"
_ANSI_YELLOW = "\x1b[33m"
_ANSI_CYAN = "\x1b[36m"
_ANSI_RESET = "\x1b[0m"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

_HARD_CAP = 120
_FOOTER_LINES = 2
_DIVIDER = "─" * 45


def _sym(unicode_char: str, ascii_fallback: str, encoding: str | None) -> str:
    """Return unicode_char if encoding is None or can represent it, else ascii_fallback."""
    if encoding is None:
        return unicode_char
    try:
        unicode_char.encode(encoding)
        return unicode_char
    except (UnicodeEncodeError, LookupError):
        return ascii_fallback


def _encode_safe(text: str, encoding: str | None) -> str:
    """Replace characters that encoding cannot represent with '?'."""
    if encoding is None:
        return text
    return text.encode(encoding, errors="replace").decode(encoding)


_ERROR_MESSAGES: dict[str, str] = {
    "no_store": "No local store found. Run: changes setup",
    "no_repos": "No repositories in watchlist. Run: changes watch add OWNER/REPO",
    "no_changes": "No changes found. Run: changes sync to fetch latest data.",
    "sync_required": "Data may be stale. Run: changes sync to update.",
    "rate_limited": "GitHub API rate limit reached. Wait and try again.",
    "llm_unavailable": "LLM unavailable; summaries use heuristics only.",
}


@dataclass
class PulseOptions:
    since: datetime | None = None
    repo: str | None = None
    category: str | None = None
    plain: bool = False
    limit: int = 20
    json_out: bool = False


@dataclass
class PulseMeta:
    total_changes: int
    synced_repos: int
    oldest_timestamp: datetime | None
    newest_timestamp: datetime | None
    truncated: bool


def _truncate_title(title: str, max_len: int = 80, encoding: str | None = None) -> str:
    if len(title) <= max_len:
        return title
    return title[: max_len - 1] + _sym("\u2026", "...", encoding)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _format_relative_time(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    now = datetime.now(timezone.utc)
    total_seconds = max(0, int((now - dt).total_seconds()))
    if total_seconds < 60:
        return "just now" if total_seconds == 0 else f"{total_seconds}s ago"
    minutes = total_seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


def _render_frame_lines(
    frame: DecisionFrame, plain: bool, encoding: str | None = None
) -> list[str]:
    prefix = "~ " if frame.confidence == Confidence.low else ""
    category_label = f"[{frame.category.value.upper()}]"
    title = _encode_safe(_truncate_title(frame.title, encoding=encoding), encoding)

    if plain:
        title_line = f"{prefix}{category_label} {title}"
    else:
        if frame.priority == Priority.urgent:
            color = _ANSI_RED
        elif frame.priority == Priority.act:
            color = _ANSI_YELLOW
        else:
            color = _ANSI_CYAN
        title_line = f"{prefix}{color}{_ANSI_BOLD}{category_label}{_ANSI_RESET} {title}"

    lines = [title_line, f"  {frame.url}"]
    if frame.tldr:
        arrow = _sym("\u21b3", "->", encoding)
        lines.append(f"  {arrow} {_encode_safe(frame.tldr, encoding)}")
    return lines


def _render_section(
    name: str,
    frames: list[DecisionFrame],
    opts: PulseOptions,
    capped: bool,
    encoding: str | None = None,
) -> list[str]:
    if not frames:
        return []

    cap = opts.limit if capped else None
    visible = frames[:cap] if cap is not None else frames

    dash = _sym("\u2500", "-", encoding)
    if opts.plain:
        header = f"{dash}{dash} {name} {dash}{dash}"
    else:
        header = f"{_ANSI_BOLD}{dash}{dash} {name} {dash}{dash}{_ANSI_RESET}"

    lines: list[str] = [header]
    for frame in visible:
        lines.extend(_render_frame_lines(frame, opts.plain, encoding=encoding))

    overflow = len(frames) - len(visible)
    if overflow > 0:
        lines.append(f"  (and {overflow} more in {name})")

    return lines


def render_pulse(
    frames: list[DecisionFrame],
    opts: PulseOptions,
    meta: PulseMeta,
    encoding: str | None = None,
) -> str:
    """Render a priority-bucketed, line-budgeted terminal summary of enriched changes.

    Returns a string (no side effects). All sections are capped at opts.limit.
    Act/Review sections are capped at opts.limit with an overflow line.
    When opts.plain=True no ANSI codes are emitted.
    When opts.json_out=True returns a JSON string with 'frames' and 'meta' keys.
    """
    visible = [f for f in frames if f.priority != Priority.ignore]

    urgent = [f for f in visible if f.priority == Priority.urgent]
    act = [f for f in visible if f.priority == Priority.act]
    review = [f for f in visible if f.priority == Priority.review]

    if opts.json_out:
        return json.dumps(
            {
                "frames": [f.model_dump(mode="json") for f in visible],
                "meta": {
                    "total_changes": meta.total_changes,
                    "synced_repos": meta.synced_repos,
                    "oldest_timestamp": (
                        meta.oldest_timestamp.isoformat()
                        if meta.oldest_timestamp
                        else None
                    ),
                    "newest_timestamp": (
                        meta.newest_timestamp.isoformat()
                        if meta.newest_timestamp
                        else None
                    ),
                    "truncated": meta.truncated,
                },
            }
        )

    section_lines: list[str] = []
    section_lines.extend(
        _render_section("Urgent", urgent, opts, capped=True, encoding=encoding)
    )
    section_lines.extend(
        _render_section("Act", act, opts, capped=True, encoding=encoding)
    )
    section_lines.extend(
        _render_section("Review", review, opts, capped=True, encoding=encoding)
    )

    # Apply hard cap leaving room for footer
    max_section_lines = _HARD_CAP - _FOOTER_LINES
    if len(section_lines) > max_section_lines:
        section_lines = section_lines[:max_section_lines]

    last_synced = _format_relative_time(meta.newest_timestamp)
    dash = _sym("\u2500", "-", encoding)
    bullet = _sym("\u2022", "*", encoding)
    footer_lines = [
        dash * 45,
        f"{meta.total_changes} changes across {meta.synced_repos} repos"
        f"  {bullet}  last synced {last_synced}",
    ]

    result = "\n".join(section_lines + footer_lines)

    if opts.plain:
        result = _strip_ansi(result)

    return result


def render_error(code: str, detail: str = "") -> str:
    """Return a human-readable error string for the given error code.

    Handles: no_store, no_repos, no_changes, sync_required,
    rate_limited, llm_unavailable.
    """
    message = _ERROR_MESSAGES.get(code, f"Unknown error: {code}")
    if detail:
        return f"Error ({code}): {message} \u2014 {detail}"
    return f"Error ({code}): {message}"
