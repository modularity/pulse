"""Summarization helpers for change entry descriptions."""

from __future__ import annotations

import logging
import os
import re

import httpx

from src.models import Confidence

logger = logging.getLogger(__name__)

_SKIP_PATTERNS = [
    re.compile(r"^#{1,6}\s"),
    re.compile(r"^\*\s[0-9a-f]{7,}"),
    re.compile(r"^<!--"),
    re.compile(r"^[-*]\s*$"),
]

_CONVENTIONAL_PREFIX = re.compile(
    r"^(feat|fix|chore|docs|refactor|perf|test|build|ci|revert|BREAKING CHANGE)[\s:(]"
)

_INLINE_MD = re.compile(r"\*\*|`|~~")

_VERSION_RE = re.compile(r"v?\d+\.\d+")

_LLM_TIMEOUT = 3.0

_LLM_ADAPTERS: dict[str, dict[str, str]] = {
    "ollama/": {
        "url": "http://localhost:11434/api/generate",
        "env_key": "",
        "auth_header": "",
    },
    "openai/": {
        "url": "https://api.openai.com/v1/chat/completions",
        "env_key": "OPENAI_API_KEY",
        "auth_header": "Authorization",
    },
    "anthropic/": {
        "url": "https://api.anthropic.com/v1/messages",
        "env_key": "ANTHROPIC_API_KEY",
        "auth_header": "x-api-key",
    },
}


def _heuristic(description: str | None, title: str = "") -> tuple[str, Confidence]:
    """Return a summary using the heuristic path."""
    if not description or not description.strip():
        return (title[:120] or "No summary available", Confidence.medium)

    first_candidate: str | None = None
    for line in description.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(p.match(stripped) for p in _SKIP_PATTERNS):
            continue
        clean = _INLINE_MD.sub("", stripped)
        if first_candidate is None:
            first_candidate = clean
        if len(clean) >= 20 or _CONVENTIONAL_PREFIX.match(clean):
            return (clean[:120], Confidence.medium)

    if first_candidate is not None:
        return (first_candidate[:120], Confidence.medium)

    return (description.strip()[:120], Confidence.medium)


def _build_llm_request(model: str, description: str) -> tuple[str, dict, dict] | None:
    """Return (url, headers, body) for the LLM adapter, or None if env var missing."""
    prompt = (
        "Summarize this release note in one sentence of 15 words or fewer, "
        f"plain text only, no markdown:\n\n{description[:2000]}"
    )

    for prefix, adapter in _LLM_ADAPTERS.items():
        if model.startswith(prefix):
            model_name = model[len(prefix) :]
            headers: dict[str, str] = {"Content-Type": "application/json"}

            if adapter["env_key"]:
                api_key = os.environ.get(adapter["env_key"])
                if not api_key:
                    logger.warning(
                        "LLM adapter %s requires env var %s which is not set; "
                        "falling back to heuristic",
                        prefix.rstrip("/"),
                        adapter["env_key"],
                    )
                    return None
                if adapter["auth_header"] == "Authorization":
                    headers["Authorization"] = f"Bearer {api_key}"
                else:
                    headers[adapter["auth_header"]] = api_key

            if prefix == "ollama/":
                body = {"model": model_name, "prompt": prompt, "stream": False}
            elif prefix == "openai/":
                body = {
                    "model": model_name,
                    "messages": [{"role": "user", "content": prompt}],
                }
            else:  # anthropic/
                body = {
                    "model": model_name,
                    "max_tokens": 64,
                    "messages": [{"role": "user", "content": prompt}],
                }

            return (adapter["url"], headers, body)

    return None


def _extract_llm_text(model: str, response_json: dict) -> str:
    """Extract the text from an LLM response dict."""
    for prefix in _LLM_ADAPTERS:
        if model.startswith(prefix):
            if prefix == "ollama/":
                return str(response_json.get("response", ""))
            if prefix == "openai/":
                choices = response_json.get("choices", [])
                if choices:
                    return str(choices[0].get("message", {}).get("content", ""))
                return ""
            if prefix == "anthropic/":
                content = response_json.get("content", [])
                if content:
                    return str(content[0].get("text", ""))
                return ""
    return ""


async def extract_tldr(
    description: str | None,
    model: str | None = None,
    title: str = "",
) -> tuple[str, Confidence]:
    """Return (tldr_text, confidence). Never raises."""
    heuristic_result = _heuristic(description, title)

    if model is None or not description or not description.strip():
        return heuristic_result

    request = _build_llm_request(model, description)
    if request is None:
        return heuristic_result

    url, headers, body = request
    try:
        async with httpx.AsyncClient(timeout=_LLM_TIMEOUT) as client:
            response = await client.post(url, json=body, headers=headers)
            response.raise_for_status()
            llm_text = _extract_llm_text(model, response.json())
    except (httpx.TimeoutException, httpx.HTTPError):
        return heuristic_result

    llm_clean = _INLINE_MD.sub("", llm_text).strip()[:120]

    versions_in_llm = set(_VERSION_RE.findall(llm_clean))
    versions_in_title = set(_VERSION_RE.findall(title))
    if versions_in_llm - versions_in_title:
        return heuristic_result

    if not llm_clean:
        return heuristic_result

    return (llm_clean, Confidence.low)
