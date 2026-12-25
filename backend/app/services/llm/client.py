import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import nullcontext, suppress
from typing import Any

import httpx

from app.core.config import settings
from app.core.tracing import record_llm_span
from app.services.context_compression import prompt_cache_model_kwargs

_PROVIDER_PREFIXES = (
    "openai/", "anthropic/", "gemini/", "vertex_ai/", "bedrock/", "azure/", "cohere/",
    "ollama/", "huggingface/", "groq/", "mistral/", "openrouter/", "deepseek/",
)


def usage_tokens(raw: dict[str, Any]) -> dict[str, int]:
    """Normalize flat provider counters and nested OpenAI-compatible usage."""
    def number(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (ValueError, TypeError, OverflowError):
            return 0

    prompt = number(raw.get("prompt_tokens"))
    details = raw.get("prompt_tokens_details") or {}
    if not isinstance(details, dict):
        details = {}
    completion = raw.get("completion_tokens_details") or {}
    if not isinstance(completion, dict):
        completion = {}
    hits = number(raw.get("prompt_cache_hit_tokens", details.get("cached_tokens")))
    return {
        "prompt_tokens": prompt,
        "completion_tokens": number(raw.get("completion_tokens")),
        "prompt_cache_hit_tokens": hits,
        "prompt_cache_miss_tokens": number(raw.get("prompt_cache_miss_tokens", prompt - hits)),
        "reasoning_tokens": number(raw.get("reasoning_tokens", completion.get("reasoning_tokens"))),
    }


class _ProviderFailure(Exception):
    def __init__(self, status: int | None, name: str):
        super().__init__(name)
        self.status = status

    @property
    def transient(self) -> bool:
        return self.status is None or self.status == 429 or 500 <= self.status < 600


class LLMClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        use_litellm: bool | None = None,
    ) -> None:
        self.use_litellm = settings.llm_use_litellm if use_litellm is None else use_litellm
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.llm_api_key
        self.model = model or settings.llm_model
        self.reasoning_effort = reasoning_effort if reasoning_effort is not None else settings.llm_reasoning_effort

    def _apply_optional_params(self, payload: dict[str, Any]) -> None:
        payload.update(prompt_cache_model_kwargs())
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort

    async def _completion(self, payload: dict[str, Any], timeout: float, attempt: int) -> dict[str, Any]:
        import litellm

        options: dict[str, Any] = {"drop_params": True}
        if self.base_url and not payload["model"].startswith(_PROVIDER_PREFIXES):
            # Keep the wire model unchanged for the HTTPX streaming path.
            options["custom_llm_provider"] = "openai"
        # LiteLLM tries its fallback chain even on a bad request. Classify the
        # primary response first and only enable that chain on eligible retries.
        if attempt:
            fallbacks = [model.strip() for model in settings.llm_fallback_models.split(",") if model.strip()]
            if fallbacks:
                options["fallbacks"] = [
                    f"openai/{fb}" if self.base_url and "/" not in fb else fb for fb in fallbacks
                ]
        try:
            response = await litellm.acompletion(
                **payload, **options, api_base=self.base_url, api_key=self.api_key, timeout=timeout, num_retries=0,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
            if status is None and exc.__cause__ is not None:
                status = getattr(exc.__cause__, "status_code", None)
            raise _ProviderFailure(status, type(exc).__name__) from exc
        return response.model_dump(exclude_none=True, warnings=False) if hasattr(response, "model_dump") else response

    async def chat_json_with_meta(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        *,
        enforce_json_object: bool = True,
        timeout: float = 90.0,
        max_retries: int = 5,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        result, meta = await self._chat_json(
            system_prompt, user_payload, enforce_json_object=enforce_json_object, timeout=timeout, max_retries=max_retries,
        )
        with suppress(Exception):  # Telemetry must never change a provider result.
            record_llm_span(model=self.model, latency_ms=meta["latency_ms"],
                            attempts=meta.get("attempts", 0), ok=meta["ok"], usage=meta["usage"])
        return result, meta

    async def _chat_json(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        *,
        enforce_json_object: bool = True,
        timeout: float = 90.0,
        max_retries: int = 5,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not self.api_key:
            return {}, {"ok": False, "reason": "no_api_key", "usage": {}, "latency_ms": 0}

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
        }
        if enforce_json_object:
            payload["response_format"] = {"type": "json_object"}
        self._apply_optional_params(payload)
        started = time.perf_counter()
        last_error: str | None = None
        status = None
        max_retries = max(0, min(5, max_retries))
        async with (nullcontext() if self.use_litellm else httpx.AsyncClient(timeout=timeout)) as client:
            for attempt in range(max_retries + 1):
                try:
                    if self.use_litellm:
                        body = await self._completion(payload, timeout, attempt)
                        status = 200
                    else:
                        response = await client.post(
                            f"{self.base_url}/chat/completions",
                            headers={"Authorization": f"Bearer {self.api_key}"},
                            json=payload,
                        )
                        status = response.status_code
                        response.raise_for_status()
                        body = response.json()
                    raw_content = str(body["choices"][0]["message"].get("content") or "")
                    usage = body.get("usage") or {}
                    if not isinstance(usage, dict):
                        usage = {}
                    counters = usage_tokens(usage)
                    latency_ms = round((time.perf_counter() - started) * 1000)
                    parsed = self._parse_json_lenient(raw_content)
                    if isinstance(parsed, dict) and bool(parsed):
                        return parsed, {
                            "ok": True,
                            "status_code": status,
                            "raw_content": raw_content,
                            "cache_reported": ("prompt_cache_hit_tokens" in usage or
                                               "cached_tokens" in (usage.get("prompt_tokens_details") or {})),
                            "usage": {**usage, **counters},
                            **counters,
                            "latency_ms": latency_ms,
                            "model": body.get("model") or self.model,
                            "attempts": attempt + 1,
                        }
                    last_error = "empty_or_invalid_json"
                except _ProviderFailure as exc:
                    status = exc.status
                    last_error = f"HTTP {status}: {exc}" if status else str(exc)
                    if not exc.transient:
                        break
                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    snippet = (exc.response.text or "")[:240].replace("\n", " ")
                    last_error = f"HTTP {status}: {snippet}"
                    if status != 429 and not 500 <= status < 600:
                        break
                except (httpx.RequestError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    last_error = type(exc).__name__
                if attempt < max_retries:
                    await asyncio.sleep(min(1.0 * 2**attempt, 20.0))
        return {}, {
            "ok": False,
            "error": last_error or "unknown_error",
            "status_code": status, "attempts": attempt + 1,
            "usage": {},
            "latency_ms": round((time.perf_counter() - started) * 1000),
        }

    @staticmethod
    def _parse_json_lenient(raw_content: str) -> dict[str, Any]:
        text = raw_content.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if len(lines) >= 2 and lines[-1].strip().startswith("```"):
                text = "\n".join(lines[1:-1]).strip()
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                try:
                    parsed = json.loads(text[start : end + 1])
                    return parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    return {}
            return {}

    async def chat_json(self, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        parsed, _meta = await self.chat_json_with_meta(system_prompt, user_payload)
        return parsed

    async def chat_text(self, system_prompt: str, user_message: str) -> str:
        if not self.api_key:
            return ""

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
        }
        self._apply_optional_params(payload)
        if self.use_litellm:
            for attempt in range(6):
                try:
                    body = await self._completion(payload, 90, attempt)
                    content = str(body["choices"][0]["message"].get("content") or "")
                    if content.strip():
                        return content
                except _ProviderFailure as exc:
                    if not exc.transient:
                        break
                except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                    pass
                if attempt < 5:
                    await asyncio.sleep(2**attempt)
            return ""
        async with httpx.AsyncClient(timeout=90) as client:
            try:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
                response.raise_for_status()
            except httpx.HTTPError:
                return ""
            return str(response.json()["choices"][0]["message"].get("content") or "")

    async def chat_text_stream(self, system_prompt: str, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        if not self.api_key:
            return

        payload_messages = [{"role": "system", "content": system_prompt}, *messages]
        payload: dict[str, Any] = {"model": self.model, "messages": payload_messages, "stream": True}
        self._apply_optional_params(payload)
        async with httpx.AsyncClient(timeout=90) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            ) as response:
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError:
                    return
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line.removeprefix("data: ").strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content")
                    if content:
                        yield str(content)
