"""Tests for src/summarize.py — extract_tldr()."""

from __future__ import annotations

import pytest
import respx
from httpx import TimeoutException

from src.models import Confidence
from src.summarize import (
    _build_llm_request,
    _extract_llm_text,
    _heuristic,
    extract_tldr,
)


class TestHeuristicPath:
    @pytest.mark.asyncio
    async def test_skips_markdown_heading(self):
        result, confidence = await extract_tldr("## What's Changed\nFixed auth bug")
        assert result == "Fixed auth bug"
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    async def test_skips_git_hash_bullet(self):
        result, confidence = await extract_tldr("* abc1234 bump dep\nAdds retry logic")
        assert result == "Adds retry logic"
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    async def test_strips_inline_bold(self):
        result, confidence = await extract_tldr("**Important**: new API endpoint added")
        assert "**" not in result
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    async def test_caps_at_120_chars(self):
        long_line = "a" * 300
        result, confidence = await extract_tldr(long_line)
        assert len(result) <= 120
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    async def test_none_description_returns_title(self):
        result, confidence = await extract_tldr(None, title="v2.0.0 release")
        assert result == "v2.0.0 release"
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    async def test_blank_description_returns_title(self):
        result, confidence = await extract_tldr("", title="Patch release")
        assert result == "Patch release"
        assert confidence == Confidence.medium


class TestLLMPath:
    @pytest.mark.asyncio
    @respx.mock
    async def test_llm_called_when_model_set(self):
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=respx.MockResponse(
                200,
                json={"response": "Removes deprecated API"},
            )
        )
        result, confidence = await extract_tldr(
            "This release removes the deprecated API endpoints that were marked for removal.",
            model="ollama/llama3",
        )
        assert result == "Removes deprecated API"
        assert confidence == Confidence.low

    @pytest.mark.asyncio
    @respx.mock
    async def test_llm_timeout_falls_back_to_heuristic(self):
        respx.post("http://localhost:11434/api/generate").mock(
            side_effect=TimeoutException("timed out")
        )
        description = "Adds retry logic for all outbound HTTP calls."
        result, confidence = await extract_tldr(description, model="ollama/llama3")
        assert confidence == Confidence.medium
        assert len(result) <= 120

    @pytest.mark.asyncio
    @respx.mock
    async def test_llm_version_hallucination_discarded(self):
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=respx.MockResponse(
                200,
                json={"response": "Upgrade to v9.9.9 now"},
            )
        )
        description = "Fixes a crash when parsing empty config files."
        result, confidence = await extract_tldr(
            description, model="ollama/llama3", title="v1.0.0 patch"
        )
        # LLM result mentions v9.9.9 which is not in title — should be discarded
        assert "v9.9.9" not in result
        assert confidence == Confidence.medium

    @pytest.mark.asyncio
    @respx.mock
    async def test_missing_api_key_skips_llm(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        # No HTTP mock registered — if an HTTP call were made the test would fail
        description = "Improves error messages across all validation routines."
        result, confidence = await extract_tldr(description, model="openai/gpt-4o-mini")
        assert confidence == Confidence.medium
        assert len(result) <= 120
        assert "Improves error messages" in result


class TestHeuristic:
    def test_blank_lines_skipped_uses_first_candidate(self):
        # Line with blank lines and short content: covers the `continue` (line 60)
        # and the first_candidate fallback (line 69-70)
        description = "\n\nshort\n"  # empty line + short line (<20 chars, no prefix)
        result, confidence = _heuristic(description)
        assert result == "short"
        assert confidence == Confidence.medium

    def test_all_skip_patterns_returns_raw_description(self):
        # All non-blank lines match skip patterns → first_candidate stays None → line 72
        description = "## heading\n<!-- comment -->"
        result, confidence = _heuristic(description)
        assert confidence == Confidence.medium
        assert len(result) <= 120

    def test_empty_description_falls_back_to_title(self):
        result, confidence = _heuristic(None, title="v1.0 release")
        assert result == "v1.0 release"
        assert confidence == Confidence.medium

    def test_no_summary_available_when_title_also_empty(self):
        result, confidence = _heuristic(None, title="")
        assert result == "No summary available"
        assert confidence == Confidence.medium


class TestBuildLlmRequest:
    def test_openai_with_api_key_returns_request(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test123")
        result = _build_llm_request("openai/gpt-4o", "A description")
        assert result is not None
        url, headers, body = result
        assert "openai" in url
        assert "Authorization" in headers
        assert headers["Authorization"].startswith("Bearer ")
        assert "messages" in body

    def test_anthropic_with_api_key_returns_request(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        result = _build_llm_request(
            "anthropic/claude-3-5-haiku-20241022", "A description"
        )
        assert result is not None
        url, headers, body = result
        assert "anthropic" in url
        assert "x-api-key" in headers
        assert headers["x-api-key"] == "sk-ant-test"
        assert "max_tokens" in body

    def test_openai_without_api_key_returns_none(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        result = _build_llm_request("openai/gpt-4o", "A description")
        assert result is None

    def test_unknown_model_returns_none(self):
        result = _build_llm_request("unknown/model-xyz", "A description")
        assert result is None

    def test_ollama_no_api_key_required(self):
        result = _build_llm_request("ollama/llama3", "A description")
        assert result is not None
        url, headers, body = result
        assert "11434" in url
        assert "prompt" in body


class TestExtractLlmText:
    def test_openai_well_formed_response(self):
        response = {"choices": [{"message": {"content": "A great summary"}}]}
        text = _extract_llm_text("openai/gpt-4o", response)
        assert text == "A great summary"

    def test_openai_empty_choices_returns_empty(self):
        text = _extract_llm_text("openai/gpt-4o", {"choices": []})
        assert text == ""

    def test_anthropic_well_formed_response(self):
        response = {"content": [{"text": "Anthropic summary"}]}
        text = _extract_llm_text("anthropic/claude-3", response)
        assert text == "Anthropic summary"

    def test_anthropic_empty_content_returns_empty(self):
        text = _extract_llm_text("anthropic/claude-3", {"content": []})
        assert text == ""

    def test_unknown_model_returns_empty(self):
        text = _extract_llm_text("unknown/model", {"response": "something"})
        assert text == ""


class TestExtractTldr:
    @pytest.mark.asyncio
    @respx.mock
    async def test_empty_llm_response_falls_back_to_heuristic(self):
        """LLM returns empty string — covers the `if not llm_clean` fallback."""
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=respx.MockResponse(200, json={"response": ""})
        )
        description = "Adds a new configuration option for timeout values."
        result, confidence = await extract_tldr(description, model="ollama/llama3")
        assert confidence == Confidence.medium
        assert len(result) > 0
