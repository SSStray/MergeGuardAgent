"""Opt-in, batched OTLP/HTTP traces. Only allowlisted metrics cross the export boundary."""

from __future__ import annotations

import base64
import re
import time
from contextlib import suppress
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from app.core.config import settings

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

_providers: list[TracerProvider] = []


def _target() -> tuple[str, str] | None:
    if settings.otel_exporter_otlp_endpoint:
        base = settings.otel_exporter_otlp_endpoint.rstrip("/")
        return (base if base.endswith("/v1/traces") else base + "/v1/traces", "")
    if settings.langfuse_host and settings.langfuse_public_key and settings.langfuse_secret_key:
        credentials = f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}".encode()
        return (
            settings.langfuse_host.rstrip("/") + "/api/public/otel/v1/traces",
            "Basic " + base64.b64encode(credentials).decode("ascii"),
        )
    return None


@lru_cache(maxsize=1)
def _tracer(endpoint: str, authorization: str):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource({"service.name": "devagent-backend"}))
    headers = {"Authorization": authorization} if authorization else None
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=headers)))
    _providers.append(provider)
    return provider.get_tracer("devagent.review")


def shutdown_tracing() -> None:
    """Drain initialized exporters once, without creating one during shutdown."""
    _tracer.cache_clear()
    while _providers:
        provider = _providers.pop()
        # Exporter failures must not prevent cleanup or expose exporter credentials.
        with suppress(Exception):
            provider.force_flush(timeout_millis=2000)
        with suppress(Exception):
            provider.shutdown()


def _label(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,128}", value)
        or re.search(r"(?i)(?:^|/)(?:[sp]k[-_]|gh[pousr]_|bearer|akia|eyJ)", value)
        or "://" in value
    ):
        return "unknown"
    return value


def _record(
    name: str,
    *,
    model: str,
    latency_ms: int,
    ok: bool,
    attempts: int = 1,
    usage: dict[str, Any] | None = None,
    strategy: str = "",
    reviewer_escalated: bool = False,
) -> None:
    target = _target()
    if target is None:
        return
    counters = {
        key: int((usage or {}).get(key) or 0)
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        )
    }
    attributes = {
        "model": _label(model),
        "latency_ms": int(latency_ms),
        "attempts": int(attempts),
        "ok": bool(ok),
        **counters,
    }
    if name == "review":
        attributes.update(strategy=_label(strategy), reviewer_escalated=bool(reviewer_escalated))
    else:
        attributes["langfuse.observation.type"] = "generation"
        attributes["gen_ai.request.model"] = attributes["model"]
        attributes["gen_ai.usage.input_tokens"] = counters["prompt_tokens"]
        attributes["gen_ai.usage.output_tokens"] = counters["completion_tokens"]
    tracer = _tracer(*target)
    end = time.time_ns()
    span = tracer.start_span(name, attributes=attributes, start_time=end - int(latency_ms * 1_000_000))
    if not ok:
        from opentelemetry.trace import StatusCode

        span.set_status(StatusCode.ERROR)
    span.end(end_time=end)


def record_llm_span(
    *, model: str, latency_ms: int, ok: bool, attempts: int = 1, usage: dict[str, Any] | None = None
) -> None:
    _record("llm", model=model, latency_ms=latency_ms, ok=ok, attempts=attempts, usage=usage)


def record_review_span(
    *,
    strategy: str,
    reviewer_escalated: bool,
    latency_ms: int,
    ok: bool,
    model: str = "offline",
    attempts: int = 0,
    usage: dict[str, Any] | None = None,
) -> None:
    _record(
        "review",
        strategy=strategy,
        reviewer_escalated=reviewer_escalated,
        latency_ms=latency_ms,
        ok=ok,
        model=model,
        attempts=attempts,
        usage=usage,
    )
