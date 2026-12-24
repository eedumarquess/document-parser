"""OpenRouter and Hugging Face speak the same chat completions protocol."""

import asyncio
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..extraction.fallback import unavailable_response
from ..extraction.model import LlmRequest, LlmResponse
from ..extraction.text import ILLEGIBLE
from .recovered_text import normalize_recovered_text

_SYSTEM_PROMPT = (
    "Recover the best possible text for the target. Return only the recovered text or [ilegivel]."
)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
HUGGINGFACE_URL = "https://router.huggingface.co/v1/chat/completions"


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    request_timeout_ms: int = 8000
    max_concurrency: int = 3
    max_retries: int = 2
    retry_base_delay_ms: int = 250

    @classmethod
    def from_env(cls) -> "ExecutionLimits":
        """Missing or invalid values fall back to the defaults."""
        return cls(
            request_timeout_ms=_int_at_least(1, "LLM_REQUEST_TIMEOUT_MS", cls().request_timeout_ms),
            max_concurrency=_int_at_least(1, "LLM_MAX_CONCURRENCY", cls().max_concurrency),
            max_retries=_int_at_least(0, "LLM_MAX_RETRIES", cls().max_retries),
            retry_base_delay_ms=_int_at_least(1, "LLM_RETRY_BASE_DELAY_MS", cls().retry_base_delay_ms),
        )


def _int_at_least(minimum: int, name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value >= minimum else default


@dataclass(frozen=True, slots=True)
class ChatProvider:
    name: str
    api_key: str = field(repr=False)
    model: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)


class RemoteLlm:
    """Never raises for provider problems: the target just stays unresolved."""

    def __init__(self, provider: ChatProvider, client: httpx.AsyncClient, limits: ExecutionLimits) -> None:
        self._provider = provider
        self._client = client
        self._limits = limits

    @property
    def model_version(self) -> str:
        return f"{self._provider.name}:{self._provider.model}"

    async def extract_targets(self, requests: list[LlmRequest]) -> list[LlmResponse]:
        slots = asyncio.Semaphore(self._limits.max_concurrency)

        async def limited(request: LlmRequest) -> LlmResponse:
            async with slots:
                return await self._recover(request)

        return list(await asyncio.gather(*(limited(request) for request in requests)))

    async def _recover(self, request: LlmRequest) -> LlmResponse:
        for attempt in range(self._limits.max_retries + 1):
            if attempt > 0:
                await asyncio.sleep(self._limits.retry_base_delay_ms * 2 ** (attempt - 1) / 1000)
            try:
                async with asyncio.timeout(self._limits.request_timeout_ms / 1000):
                    response = await self._ask(request)
            except (httpx.TransportError, TimeoutError):
                continue
            if response.is_success:
                return _parse(request, response)
            if response.status_code not in (408, 429) and response.status_code < 500:
                break
        return unavailable_response(request.target_id)

    async def _ask(self, request: LlmRequest) -> httpx.Response:
        return await self._client.post(
            self._provider.url,
            headers={"Authorization": f"Bearer {self._provider.api_key}", **self._provider.headers},
            json={
                "model": self._provider.model,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": request.prompt},
                ],
                "temperature": 0,
            },
        )


def _parse(request: LlmRequest, response: httpx.Response) -> LlmResponse:
    try:
        body: Any = response.json()
        content = body["choices"][0]["message"]["content"]
        text = ILLEGIBLE if content is None else str(content).strip()
    except (KeyError, IndexError):
        text = ILLEGIBLE
    except (ValueError, TypeError):
        return unavailable_response(request.target_id)
    return LlmResponse(request.target_id, text, normalize_recovered_text(text))


def provider_from_env() -> ChatProvider | None:
    """Hugging Face wins when both keys are set; None means no remote LLM."""

    def setting(name: str, default: str = "") -> str:
        return os.environ.get(name, "").strip() or default

    if key := setting("HUGGINGFACE_API_KEY"):
        return ChatProvider(
            name="huggingface",
            api_key=key,
            model=setting("HUGGINGFACE_MODEL", "tgi"),
            url=setting("HUGGINGFACE_BASE_URL", HUGGINGFACE_URL),
        )
    if key := setting("OPENROUTER_API_KEY"):
        headers = {"X-Title": setting("OPENROUTER_APP_NAME", "document-parser")}
        if site_url := setting("OPENROUTER_SITE_URL"):
            headers["HTTP-Referer"] = site_url
        return ChatProvider(
            name="openrouter",
            api_key=key,
            model=setting("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
            url=setting("OPENROUTER_BASE_URL", OPENROUTER_URL),
            headers=headers,
        )
    return None
