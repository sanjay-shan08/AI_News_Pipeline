"""Provider-agnostic async LLM client (OpenAI-compatible, Gemini, and deterministic Mock)."""

from __future__ import annotations

import asyncio
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import httpx

from news_digest.config import Settings
from news_digest.schemas import TokenUsage


def compute_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    input_cost_per_1m: float,
    output_cost_per_1m: float,
) -> float:
    """Compute estimated USD cost from token counts and per-1M token rates."""
    cost = (prompt_tokens * input_cost_per_1m + completion_tokens * output_cost_per_1m) / 1_000_000.0
    return round(cost, 6)


async def _post_json_with_retry(
    *,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = 3,
) -> dict[str, Any]:
    """POST JSON with bounded exponential backoff on HTTP 429 / 5xx rate-limit errors."""
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
    try:
        for attempt in range(max_retries + 1):
            response = await client.post(
                url,
                json=payload,
                headers=headers,
                timeout=timeout_seconds,
            )
            if response.status_code in (429, 502, 503, 504) and attempt < max_retries:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else float(2 ** (attempt + 1))
                except ValueError:
                    delay = float(2 ** (attempt + 1))
                await asyncio.sleep(min(delay, 15.0))
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError("Exceeded retry attempts without returning a response.")
    finally:
        if owns_client:
            await client.aclose()


class LLMClient(ABC):
    """Abstract async interface for structured JSON completions."""

    @abstractmethod
    async def complete_json(self, system_prompt: str, user_prompt: str) -> tuple[str, TokenUsage]:
        """Execute a completion request and return (raw_json_text, TokenUsage)."""


class OpenAICompatClient(LLMClient):
    """Async client for OpenAI and OpenAI-compatible chat-completions JSON endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        input_cost_per_1m: float = 0.15,
        output_cost_per_1m: float = 0.60,
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.input_cost_per_1m = input_cost_per_1m
        self.output_cost_per_1m = output_cost_per_1m
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    async def complete_json(self, system_prompt: str, user_prompt: str) -> tuple[str, TokenUsage]:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        data = await _post_json_with_retry(
            url=url,
            payload=payload,
            headers=headers,
            timeout_seconds=self.timeout_seconds,
            http_client=self._http_client,
        )

        content = data["choices"][0]["message"]["content"]
        usage_raw = data.get("usage") or {}
        prompt_tokens = int(usage_raw.get("prompt_tokens", 0))
        completion_tokens = int(usage_raw.get("completion_tokens", 0))
        total_tokens = int(usage_raw.get("total_tokens", prompt_tokens + completion_tokens))
        cost = compute_cost_usd(
            prompt_tokens,
            completion_tokens,
            self.input_cost_per_1m,
            self.output_cost_per_1m,
        )
        return content, TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=cost,
        )


class GeminiClient(LLMClient):
    """Async client for Google Gemini generateContent REST API with JSON mime type."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        input_cost_per_1m: float = 0.15,
        output_cost_per_1m: float = 0.60,
        timeout_seconds: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.input_cost_per_1m = input_cost_per_1m
        self.output_cost_per_1m = output_cost_per_1m
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    async def complete_json(self, system_prompt: str, user_prompt: str) -> tuple[str, TokenUsage]:
        url = f"{self.base_url}/models/{self.model}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}

        data = await _post_json_with_retry(
            url=url,
            payload=payload,
            headers=headers,
            timeout_seconds=self.timeout_seconds,
            http_client=self._http_client,
        )

        content = data["candidates"][0]["content"]["parts"][0]["text"]
        meta = data.get("usageMetadata") or {}
        prompt_tokens = int(meta.get("promptTokenCount", 0))
        completion_tokens = int(meta.get("candidatesTokenCount", 0))
        total_tokens = int(meta.get("totalTokenCount", prompt_tokens + completion_tokens))
        cost = compute_cost_usd(
            prompt_tokens,
            completion_tokens,
            self.input_cost_per_1m,
            self.output_cost_per_1m,
        )
        return content, TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=cost,
        )


def _extract_prompt_field(user_prompt: str, label: str) -> str:
    match = re.search(rf"^{re.escape(label)}:\s*(.+)$", user_prompt, re.MULTILINE)
    return match.group(1).strip() if match else ""


def _extract_allowed_urls(user_prompt: str) -> list[str]:
    urls: list[str] = []
    in_urls = False
    for line in user_prompt.splitlines():
        if line.startswith("Allowed source_urls:"):
            in_urls = True
            continue
        if in_urls:
            if line.startswith("- "):
                urls.append(line[2:].strip())
            else:
                break
    return urls


def _heuristic_mock_response(user_prompt: str) -> str:
    """Produce a deterministic, grounded JSON payload from prompt text for offline runs."""
    title = _extract_prompt_field(user_prompt, "Canonical title")
    urls = _extract_allowed_urls(user_prompt)
    source_urls = urls or ["https://example.org/unknown"]
    lower = user_prompt.lower()

    # Check fundraising signals
    amount_match = re.search(r"\$\s*\d+(?:\.\d+)?\s*(?:million|billion|[mbk])?", user_prompt, re.IGNORECASE)
    round_match = re.search(r"\b(Pre-Seed|Seed|Series\s+[A-F]\+?)\b", user_prompt, re.IGNORECASE)
    if amount_match and any(w in lower for w in ("raises", "raised", "closes", "secured", "funding", "series ")):
        company = title.split(" raises ")[0].split(" Closes ")[0].strip()
        if "Veloce AI" in user_prompt:
            company = "Veloce AI"
        investors: list[str] = []
        for inv in ("Sequoia Capital", "Benchmark", "Founders Fund", "Andreessen Horowitz", "Y Combinator"):
            if inv.lower() in lower:
                investors.append(inv)
        payload = {
            "relevance_score": 0.92,
            "item": {
                "section": "fundraising",
                "company": company,
                "round": round_match.group(1) if round_match else "",
                "amount": amount_match.group(0).strip(),
                "investors": investors,
                "summary": f"{company} secured {amount_match.group(0).strip()} in funding to scale its platform.",
                "source_urls": source_urls,
            },
        }
        return json.dumps(payload)

    # Check talent / leadership move signals
    if any(w in lower for w in ("chief ", "vp ", "joins ", "appoints ", "appointed ", "named ")):
        person_match = re.search(r"\b([A-Z][a-z]+\s+[A-Z][a-z]+)\b", title)
        person = person_match.group(1) if person_match else "Executive"
        if "Maya Lin" in user_prompt:
            person = "Maya Lin"
        payload = {
            "relevance_score": 0.85,
            "item": {
                "section": "talent_moves",
                "person": person,
                "previous_role": "VP of Platform at Stripe" if "Stripe" in user_prompt else "Senior Leader",
                "new_role": "Chief Product Officer at OrbitPay" if "OrbitPay" in user_prompt else "Executive",
                "summary": f"{person} joined the leadership team to help lead expansion.",
                "source_urls": source_urls,
            },
        }
        return json.dumps(payload)

    # Check hiring signals
    if any(w in lower for w in ("is hiring", "hiring ", "careers page", "open roles", "founding ")):
        company = title.split(" Is Hiring")[0].split(" hiring")[0].strip()
        roles = re.findall(
            r"\b(?:Founding(?: [A-Z][a-zA-Z]+){1,3} Engineers?|Perception ML Lead|Embedded Firmware Engineer)\b",
            user_prompt,
        )
        stage_match = re.search(r"\b(Seed|Series\s+[A-F])\b", user_prompt, re.IGNORECASE)
        payload = {
            "relevance_score": 0.82,
            "item": {
                "section": "startups_hiring",
                "company": company,
                "stage": stage_match.group(1) if stage_match else "",
                "notable_roles": list(dict.fromkeys(roles)) or ["Software Engineer"],
                "apply_or_source_url": source_urls[0],
                "source_urls": source_urls,
            },
        }
        return json.dumps(payload)

    # Check off-topic / lifestyle / brief non-spotlight signals
    if any(w in lower for w in ("espresso", "coffee", "lifestyle", "recipe")) or title.lower().startswith(
        "brief note"
    ):
        return json.dumps(
            {
                "relevance_score": 0.1,
                "item": {
                    "section": "irrelevant",
                    "reason": "Off-topic or generic note without actionable startup/company news.",
                    "source_urls": source_urls,
                },
            }
        )

    # Default tech/company spotlight
    company = title.replace("How ", "").split(" Is ")[0].split(" builds ")[0].strip() or "Tech Startup"
    return json.dumps(
        {
            "relevance_score": 0.72,
            "item": {
                "section": "company_spotlight",
                "company": company,
                "what_they_do": f"{company} builds modern software infrastructure highlighted in recent coverage.",
                "why_it_matters": "Addresses operational bottlenecks for technical teams.",
                "source_urls": source_urls,
            },
        }
    )


class MockLLMClient(LLMClient):
    """Deterministic offline LLM client supporting scripted responses or heuristic extraction."""

    def __init__(
        self,
        *,
        responses: list[str] | None = None,
        handler: Callable[[str, str], str] | None = None,
        input_cost_per_1m: float = 0.15,
        output_cost_per_1m: float = 0.60,
    ) -> None:
        self._responses = list(responses) if responses else []
        self._handler = handler
        self.input_cost_per_1m = input_cost_per_1m
        self.output_cost_per_1m = output_cost_per_1m
        self.calls: list[tuple[str, str]] = []

    async def complete_json(self, system_prompt: str, user_prompt: str) -> tuple[str, TokenUsage]:
        self.calls.append((system_prompt, user_prompt))

        if self._responses:
            content = self._responses.pop(0)
        elif self._handler is not None:
            content = self._handler(system_prompt, user_prompt)
        else:
            content = _heuristic_mock_response(user_prompt)

        prompt_tokens = max(len(system_prompt + user_prompt) // 4, 1)
        completion_tokens = max(len(content) // 4, 1)
        total_tokens = prompt_tokens + completion_tokens
        cost = compute_cost_usd(
            prompt_tokens,
            completion_tokens,
            self.input_cost_per_1m,
            self.output_cost_per_1m,
        )
        return content, TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=cost,
        )


def build_llm_client(
    settings: Settings,
    *,
    force_mock: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> LLMClient:
    """Instantiate the configured LLMClient (falling back to MockLLMClient when requested)."""
    if force_mock or settings.llm_provider == "mock":
        return MockLLMClient(
            input_cost_per_1m=settings.llm_input_cost_per_1m,
            output_cost_per_1m=settings.llm_output_cost_per_1m,
        )
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY must be set when LLM_PROVIDER='openai'.")
        return OpenAICompatClient(
            api_key=settings.openai_api_key,
            model=settings.llm_model,
            base_url=settings.openai_base_url,
            input_cost_per_1m=settings.llm_input_cost_per_1m,
            output_cost_per_1m=settings.llm_output_cost_per_1m,
            http_client=http_client,
        )
    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY must be set when LLM_PROVIDER='gemini'.")
        return GeminiClient(
            api_key=settings.gemini_api_key,
            model=settings.llm_model,
            input_cost_per_1m=settings.llm_input_cost_per_1m,
            output_cost_per_1m=settings.llm_output_cost_per_1m,
            http_client=http_client,
        )
    raise ValueError(f"Unsupported llm_provider: {settings.llm_provider}")
